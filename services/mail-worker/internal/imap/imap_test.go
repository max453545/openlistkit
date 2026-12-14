package imap

import (
	"bytes"
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"

	"github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

func TestParseAndClassifyInbound(t *testing.T) {
	// 1. RFC 3464 multipart/report DSN bounce with nested message/rfc822 original Message-ID
	dsnRaw := strings.Join([]string{
		"From: Mail Delivery Subsystem <MAILER-DAEMON@mx.google.com>",
		"To: sender@acme.com",
		"Subject: Delivery Status Notification (Failure)",
		"Message-ID: <dsn-1@mx.google.com>",
		`Content-Type: multipart/report; report-type=delivery-status; boundary="DSNBOUNDARY"`,
		"",
		"--DSNBOUNDARY",
		"Content-Type: text/plain; charset=utf-8",
		"",
		"Your message to bad@invalid.example could not be delivered.",
		"--DSNBOUNDARY",
		"Content-Type: message/delivery-status",
		"",
		"Reporting-MTA: dns; mx.google.com",
		"",
		"Final-Recipient: rfc822; bad@invalid.example",
		"Action: failed",
		"Status: 5.1.1",
		"Diagnostic-Code: smtp; 550 5.1.1 The email account that you tried to reach does not exist.",
		"--DSNBOUNDARY",
		"Content-Type: message/rfc822",
		"",
		"From: sender@acme.com",
		"To: bad@invalid.example",
		"Subject: Original pitch",
		"Message-ID: <orig-msg-42@acme.com>",
		"",
		"Original body",
		"--DSNBOUNDARY--",
	}, "\r\n")

	b, err := ParseAndClassify([]byte(dsnRaw), "sender@acme.com", "OLK-WARMUP")
	if err != nil {
		t.Fatalf("ParseAndClassify DSN: %v", err)
	}
	if b.EventType != "bounce" || b.BounceCode != "550 5.1.1" || b.InReplyTo != "<orig-msg-42@acme.com>" {
		t.Fatalf("unexpected DSN parsed result: %+v", b)
	}

	// 2. Normal human reply with quoted-printable + HTML alternative
	replyRaw := strings.Join([]string{
		"From: Alice Prospect <alice@prospect.com>",
		"To: sender@acme.com",
		"Subject: Re: Quick question",
		"Message-ID: <reply-99@prospect.com>",
		"In-Reply-To: <orig-msg-42@acme.com>",
		"References: <orig-msg-42@acme.com>",
		`Content-Type: multipart/alternative; boundary="ALTBOUND"`,
		"",
		"--ALTBOUND",
		"Content-Type: text/plain; charset=utf-8",
		"Content-Transfer-Encoding: quoted-printable",
		"",
		"Sounds great=2C let's talk Tuesday!",
		"--ALTBOUND",
		"Content-Type: text/html; charset=utf-8",
		"",
		"<p>Sounds great, let's talk Tuesday!</p>",
		"--ALTBOUND--",
	}, "\r\n")

	r, err := ParseAndClassify([]byte(replyRaw), "sender@acme.com", "OLK-WARMUP")
	if err != nil {
		t.Fatalf("ParseAndClassify reply: %v", err)
	}
	if r.EventType != "reply" || r.FromEmail != "alice@prospect.com" || r.InReplyTo != "<orig-msg-42@acme.com>" || !strings.Contains(r.BodyText, "Sounds great, let's talk Tuesday!") {
		t.Fatalf("unexpected reply parsed: %+v", r)
	}

	// 3. OOF auto-reply
	oofRaw := strings.Join([]string{
		"From: bob@prospect.com",
		"To: sender@acme.com",
		"Subject: Automatic reply: Out of Office",
		"Auto-Submitted: auto-replied",
		"Message-ID: <oof-1@prospect.com>",
		"",
		"I am currently out of the office until Monday.",
	}, "\r\n")
	oof, err := ParseAndClassify([]byte(oofRaw), "sender@acme.com", "OLK-WARMUP")
	if err != nil || oof.EventType != "oof" {
		t.Fatalf("expected oof, got %+v err=%v", oof, err)
	}

	// 4. Warmup email tagged OLK-WARMUP
	wuRaw := strings.Join([]string{
		"From: peer@acme.com",
		"To: sender@acme.com",
		"Subject: [OLK-WARMUP] Quick sync",
		"Message-ID: <wu-1@acme.com>",
		"X-OpenListKit-Warmup: OLK-WARMUP",
		"",
		"Warmup check-in",
	}, "\r\n")
	wu, err := ParseAndClassify([]byte(wuRaw), "sender@acme.com", "OLK-WARMUP")
	if err != nil || wu.EventType != "warmup_reply" {
		t.Fatalf("expected warmup_reply, got %+v err=%v", wu, err)
	}
}

type memIMAPStore struct {
	mu        sync.Mutex
	mailboxes []store.Mailbox
	seen      map[string]bool
	events    []store.InboundEvent
	synced    []string
}

func (m *memIMAPStore) ListActiveMailboxes(_ context.Context) ([]store.Mailbox, error) {
	return m.mailboxes, nil
}
func (m *memIMAPStore) UpdateMailboxSyncedAt(_ context.Context, id string, _ string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.synced = append(m.synced, id)
	return nil
}
func (m *memIMAPStore) ClaimMailpitSeen(_ context.Context, mbID, msgID string) (bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	k := mbID + ":" + msgID
	if m.seen[k] {
		return false, nil
	}
	m.seen[k] = true
	return true, nil
}
func (m *memIMAPStore) PushInboundEvent(_ context.Context, ev store.InboundEvent) (string, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.events = append(m.events, ev)
	return "1-0", nil
}

func TestMailpitWatcherPollOnce(t *testing.T) {
	inboundRaw := "From: lead@prospect.com\r\nTo: mb1@acme.com\r\nSubject: Re: Demo\r\nMessage-ID: <in-1@prospect.com>\r\nIn-Reply-To: <out-1@acme.com>\r\n\r\nYes, send a calendar invite.\r\n"
	outboundRaw := "From: mb1@acme.com\r\nTo: other@outside.com\r\nSubject: Cold pitch\r\nMessage-ID: <out-1@acme.com>\r\n\r\nHello!\r\n"

	mpSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/v1/messages":
			_ = json.NewEncoder(w).Encode(MailpitMessagesResponse{
				Total: 2,
				Count: 2,
				Messages: []MailpitMessageSummary{
					{ID: "mp-in-1", From: MailpitAddress{Address: "lead@prospect.com"}, To: []MailpitAddress{{Address: "mb1@acme.com"}}},
					{ID: "mp-out-1", From: MailpitAddress{Address: "mb1@acme.com"}, To: []MailpitAddress{{Address: "other@outside.com"}}},
				},
			})
		case "/api/v1/message/mp-in-1/raw":
			_, _ = w.Write([]byte(inboundRaw))
		case "/api/v1/message/mp-out-1/raw":
			_, _ = w.Write([]byte(outboundRaw))
		default:
			http.NotFound(w, r)
		}
	}))
	defer mpSrv.Close()

	st := &memIMAPStore{
		mailboxes: []store.Mailbox{{
			ID:          "mb-1",
			WorkspaceID: "ws-1",
			Email:       "mb1@acme.com",
			Provider:    "mailpit",
			Status:      "active",
		}},
		seen: make(map[string]bool),
	}

	w := &Watcher{
		Store:   st,
		Mailpit: NewMailpitClient(mpSrv.URL + "/api/v1"),
		Metrics: &health.Metrics{},
	}

	if err := w.PollOnce(context.Background()); err != nil {
		t.Fatalf("PollOnce: %v", err)
	}
	// Second poll must deduplicate mp-in-1.
	if err := w.PollOnce(context.Background()); err != nil {
		t.Fatalf("PollOnce 2: %v", err)
	}

	if len(st.events) != 1 {
		t.Fatalf("expected 1 inbound event (outbound filtered + deduped), got %d: %+v", len(st.events), st.events)
	}
	if st.events[0].EventType != "reply" || st.events[0].FromEmail != "lead@prospect.com" {
		t.Fatalf("unexpected event: %+v", st.events[0])
	}
}

type bytesLiteral struct {
	*bytes.Reader
	size int64
}

func (b bytesLiteral) Size() int64 { return b.size }

func TestRealIMAPServerFetchAndMarkSeen(t *testing.T) {
	memSrv := imapmemserver.New()
	user := imapmemserver.NewUser("alice@acme.com", "secret123")
	memSrv.AddUser(user)
	_ = user.Create("INBOX", nil)

	rawMsg := []byte("From: prospect@buyer.com\r\nTo: alice@acme.com\r\nSubject: Re: Proposal\r\nMessage-ID: <imap-1@buyer.com>\r\nIn-Reply-To: <sent-1@acme.com>\r\n\r\nLet's chat!\r\n")
	if _, err := user.Append("INBOX", bytesLiteral{bytes.NewReader(rawMsg), int64(len(rawMsg))}, &imap.AppendOptions{}); err != nil {
		t.Fatalf("Append INBOX: %v", err)
	}

	imapSrv := imapserver.New(&imapserver.Options{
		NewSession: func(conn *imapserver.Conn) (imapserver.Session, *imapserver.GreetingData, error) {
			return memSrv.NewSession(), nil, nil
		},
		InsecureAuth: true,
		Caps: imap.CapSet{
			imap.CapIMAP4rev1: {},
			imap.CapMove:      {},
		},
	})
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen imap: %v", err)
	}
	go func() { _ = imapSrv.Serve(ln) }()
	t.Cleanup(func() {
		_ = imapSrv.Close()
		_ = ln.Close()
	})

	host, portStr, _ := net.SplitHostPort(ln.Addr().String())
	port, _ := strconv.Atoi(portStr)

	vault, _ := crypto.NewVaultFromHex("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
	wsID := "550e8400-e29b-41d4-a716-446655440000"
	enc, _ := vault.EncryptCredentials(wsID, crypto.MailboxCredentials{
		Username: "alice@acme.com",
		Password: "secret123",
	})

	st := &memIMAPStore{
		mailboxes: []store.Mailbox{{
			ID:                   "mb-imap-1",
			WorkspaceID:          wsID,
			Email:                "alice@acme.com",
			Provider:             "smtp",
			IMAPHost:             host,
			IMAPPort:             port,
			IMAPUseTLS:           false,
			EncryptedCredentials: enc,
			Status:               "active",
		}},
		seen: make(map[string]bool),
	}

	w := &Watcher{
		Store:   st,
		Vault:   vault,
		Metrics: &health.Metrics{},
	}

	if err := w.PollOnce(context.Background()); err != nil {
		t.Fatalf("PollOnce IMAP: %v", err)
	}
	// Second poll must find 0 UNSEEN messages because first poll marked \Seen.
	if err := w.PollOnce(context.Background()); err != nil {
		t.Fatalf("PollOnce IMAP 2: %v", err)
	}

	if len(st.events) != 1 {
		t.Fatalf("expected 1 IMAP inbound event, got %d", len(st.events))
	}
	if st.events[0].EventType != "reply" || st.events[0].RFCMessageID != "<imap-1@buyer.com>" {
		t.Fatalf("unexpected IMAP event: %+v", st.events[0])
	}
}
