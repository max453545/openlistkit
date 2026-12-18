package sender

import (
	"bufio"
	"context"
	"encoding/base64"
	"io"
	"net"
	"net/mail"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

type memSenderStore struct {
	mu           sync.Mutex
	suppressed   map[string]bool
	mailboxes    map[string]store.Mailbox
	sendJobs     map[string]*store.SendJobRow
	dailySent    map[string]int64
	statuses     map[string]string
	successCalls []store.SendSuccessParams
}

func newMemSenderStore() *memSenderStore {
	return &memSenderStore{
		suppressed: make(map[string]bool),
		mailboxes:  make(map[string]store.Mailbox),
		sendJobs:   make(map[string]*store.SendJobRow),
		dailySent:  make(map[string]int64),
		statuses:   make(map[string]string),
	}
}

func (m *memSenderStore) IsSuppressed(_ context.Context, ws, email string) (bool, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.suppressed[ws+":"+strings.ToLower(email)], nil
}

func (m *memSenderStore) GetMailbox(_ context.Context, _, mailboxID string) (*store.Mailbox, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	mb, ok := m.mailboxes[mailboxID]
	if !ok {
		return nil, io.EOF
	}
	return &mb, nil
}

func (m *memSenderStore) GetSendJob(_ context.Context, _, sendJobID string) (*store.SendJobRow, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.sendJobs[sendJobID], nil
}

func (m *memSenderStore) GetWarmupConfig(_ context.Context, _, _ string) (*store.WarmupConfig, error) {
	return nil, nil
}

func (m *memSenderStore) GetMailboxDailySent(_ context.Context, mailboxID string, now time.Time) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.dailySent[store.RateLimitKey(mailboxID, now)], nil
}

func (m *memSenderStore) IncrMailboxDailySent(_ context.Context, mailboxID string, now time.Time) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	k := store.RateLimitKey(mailboxID, now)
	m.dailySent[k]++
	return m.dailySent[k], nil
}

func (m *memSenderStore) MarkSendJobStatus(_ context.Context, _, sendJobID, status, _ string, _ bool) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.statuses[sendJobID] = status
	return nil
}

func (m *memSenderStore) RecordSendSuccess(_ context.Context, p store.SendSuccessParams) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.statuses[p.SendJobID] = "sent"
	m.successCalls = append(m.successCalls, p)
	return nil
}

func (m *memSenderStore) MarkWarmupLogFailed(_ context.Context, _, _, _ string) error {
	return nil
}

type capturedSMTPMsg struct {
	AuthLine string
	MailFrom string
	RcptTo   string
	Data     string
}

func startCaptureSMTPServer(t *testing.T) (port int, captured *[]capturedSMTPMsg, mu *sync.Mutex) {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen smtp: %v", err)
	}
	var msgs []capturedSMTPMsg
	var m sync.Mutex

	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func(conn net.Conn) {
				defer func() { _ = conn.Close() }()
				_, _ = io.WriteString(conn, "220 capture.smtp.local ESMTP\r\n")
				r := bufio.NewReader(conn)
				var cur capturedSMTPMsg
				for {
					line, err := r.ReadString('\n')
					if err != nil {
						return
					}
					trimmed := strings.TrimRight(line, "\r\n")
					upper := strings.ToUpper(trimmed)
					switch {
					case strings.HasPrefix(upper, "EHLO"), strings.HasPrefix(upper, "HELO"):
						_, _ = io.WriteString(conn, "250-capture.smtp.local\r\n250 AUTH PLAIN XOAUTH2\r\n")
					case strings.HasPrefix(upper, "AUTH "):
						cur.AuthLine = trimmed
						_, _ = io.WriteString(conn, "235 2.7.0 Authentication successful\r\n")
					case strings.HasPrefix(upper, "MAIL FROM:"):
						cur.MailFrom = trimmed
						_, _ = io.WriteString(conn, "250 2.1.0 Ok\r\n")
					case strings.HasPrefix(upper, "RCPT TO:"):
						cur.RcptTo = trimmed
						_, _ = io.WriteString(conn, "250 2.1.5 Ok\r\n")
					case upper == "DATA":
						_, _ = io.WriteString(conn, "354 End data with <CR><LF>.<CR><LF>\r\n")
						var body strings.Builder
						for {
							dline, derr := r.ReadString('\n')
							if derr != nil {
								return
							}
							if dline == ".\r\n" || dline == ".\n" {
								break
							}
							body.WriteString(dline)
						}
						cur.Data = body.String()
						m.Lock()
						msgs = append(msgs, cur)
						m.Unlock()
						_, _ = io.WriteString(conn, "250 2.0.0 Queued\r\n")
					case upper == "QUIT":
						_, _ = io.WriteString(conn, "221 Bye\r\n")
						return
					default:
						_, _ = io.WriteString(conn, "500 Unknown\r\n")
					}
				}
			}(c)
		}
	}()
	t.Cleanup(func() { _ = ln.Close() })
	return ln.Addr().(*net.TCPAddr).Port, &msgs, &m
}

func TestSpintaxAndWeekdayRampUp(t *testing.T) {
	tpl := "{Hi|Hello} {there|friend}, checking in about {{company}}"
	r1 := RenderSpintax(tpl, "job-seed-123")
	r2 := RenderSpintax(tpl, "job-seed-123")
	if r1 != r2 {
		t.Fatalf("expected deterministic output for same seed: %q vs %q", r1, r2)
	}
	if !strings.Contains(r1, "{{company}}") {
		t.Fatalf("expected {{company}} preserved, got %q", r1)
	}
	if strings.Contains(r1, "|") {
		t.Fatalf("expected all spintax resolved, got %q", r1)
	}

	// Weekday ramp-up: 1 -> 5 -> 9 -> 13 -> 17 -> 21 -> 25
	want := []int{1, 5, 9, 13, 17, 21, 25, 25}
	for wd, w := range want {
		if got := RampUpDailyCeiling(wd); got != w {
			t.Fatalf("RampUpDailyCeiling(%d) = %d, want %d", wd, got, w)
		}
	}

	// Monday to Monday across a weekend = 5 weekdays (Tue..Fri + Mon)
	mon1 := time.Date(2026, 12, 7, 10, 0, 0, 0, time.UTC)
	mon2 := time.Date(2026, 12, 14, 10, 0, 0, 0, time.UTC)
	if got := WeekdaysElapsed(mon1, mon2); got != 5 {
		t.Fatalf("WeekdaysElapsed across weekend = %d, want 5", got)
	}
}

func TestSenderEnforcementRFC8058AndXOAUTH2(t *testing.T) {
	port, captured, mu := startCaptureSMTPServer(t)
	vault, err := crypto.NewVaultFromHex("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}
	wsID := "550e8400-e29b-41d4-a716-446655440000"
	mbID := "550e8400-e29b-41d4-a716-446655440010"

	encCreds, err := vault.EncryptCredentials(wsID, crypto.MailboxCredentials{
		Username:    "sender@acme.com",
		AccessToken: "ya29.oauth-test-token",
	})
	if err != nil {
		t.Fatalf("EncryptCredentials: %v", err)
	}

	st := newMemSenderStore()
	now := time.Date(2026, 12, 14, 15, 0, 0, 0, time.UTC)
	st.mailboxes[mbID] = store.Mailbox{
		ID:                   mbID,
		WorkspaceID:          wsID,
		Email:                "sender@acme.com",
		DisplayName:          "Alice Sender",
		Provider:             "gmail_oauth",
		SMTPHost:             "127.0.0.1",
		SMTPPort:             port,
		SMTPUseTLS:           false,
		EncryptedCredentials: encCreds,
		DailyLimit:           1,
		Status:               "active",
		CreatedAt:            now,
	}
	st.suppressed[wsID+":blocked@example.com"] = true

	eng := &Engine{
		Store:                st,
		Vault:                vault,
		Transport:            &NetSMTPTransport{HeloDomain: "sender.local", Timeout: 3 * time.Second},
		Metrics:              &health.Metrics{},
		EnforceRampupCeiling: true,
		Now:                  func() time.Time { return now },
	}

	ctx := context.Background()

	// 1. Suppressed recipient must be skipped before SMTP.
	res1, err := eng.ProcessSendJob(ctx, store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440101",
		WorkspaceID: wsID,
		MailboxID:   mbID,
		ToEmail:     "BLOCKED@example.com",
		Subject:     "Hi",
		BodyText:    "Body",
	})
	if err != nil || res1 != "suppressed" {
		t.Fatalf("expected suppressed, got %q err=%v", res1, err)
	}

	// 2. Allowed send with RFC 8058 unsubscribe + XOAUTH2 + threading headers.
	res2, err := eng.ProcessSendJob(ctx, store.SendJobMessage{
		SendJobID:      "550e8400-e29b-41d4-a716-446655440102",
		WorkspaceID:    wsID,
		CampaignID:     "550e8400-e29b-41d4-a716-446655440200",
		MailboxID:      mbID,
		ToEmail:        "lead@example.com",
		Subject:        "{Quick question|Hello}",
		BodyText:       "Body line 1\nBody line 2",
		MessageID:      "<msg-2@acme.com>",
		InReplyTo:      "<msg-1@acme.com>",
		References:     "<msg-0@acme.com> <msg-1@acme.com>",
		UnsubscribeURL: "http://localhost:8000/api/v1/unsubscribe/tok123",
	})
	if err != nil || res2 != "sent" {
		t.Fatalf("expected sent, got %q err=%v", res2, err)
	}

	// 3. Second send on same day hits daily/ramp-up limit (1/day) -> skipped_ratelimit.
	res3, err := eng.ProcessSendJob(ctx, store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440103",
		WorkspaceID: wsID,
		MailboxID:   mbID,
		ToEmail:     "lead2@example.com",
		Subject:     "Second",
		BodyText:    "Body",
	})
	if err != nil || res3 != "skipped_ratelimit" {
		t.Fatalf("expected skipped_ratelimit, got %q err=%v", res3, err)
	}

	mu.Lock()
	defer mu.Unlock()
	if len(*captured) != 1 {
		t.Fatalf("expected exactly 1 SMTP message sent, got %d", len(*captured))
	}
	msg := (*captured)[0]

	wantAuth := "AUTH XOAUTH2 " + base64.StdEncoding.EncodeToString([]byte("user=sender@acme.com\x01auth=Bearer ya29.oauth-test-token\x01\x01"))
	if msg.AuthLine != wantAuth {
		t.Fatalf("XOAUTH2 auth mismatch:\n got: %q\nwant: %q", msg.AuthLine, wantAuth)
	}

	parsed, err := mail.ReadMessage(strings.NewReader(msg.Data))
	if err != nil {
		t.Fatalf("ReadMessage: %v", err)
	}
	if got := parsed.Header.Get("List-Unsubscribe"); got != "<http://localhost:8000/api/v1/unsubscribe/tok123>" {
		t.Fatalf("List-Unsubscribe = %q", got)
	}
	if got := parsed.Header.Get("List-Unsubscribe-Post"); got != "List-Unsubscribe=One-Click" {
		t.Fatalf("List-Unsubscribe-Post = %q", got)
	}
	if got := parsed.Header.Get("In-Reply-To"); got != "<msg-1@acme.com>" {
		t.Fatalf("In-Reply-To = %q", got)
	}
	if got := parsed.Header.Get("Message-ID"); got != "<msg-2@acme.com>" {
		t.Fatalf("Message-ID = %q", got)
	}
}

func TestSkipsAuthWhenServerOmitsAuthExtension(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	t.Cleanup(func() { _ = ln.Close() })

	var authAttempted bool
	var mu sync.Mutex
	var delivered int
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func(conn net.Conn) {
				defer func() { _ = conn.Close() }()
				_, _ = io.WriteString(conn, "220 noauth.smtp.local ESMTP\r\n")
				r := bufio.NewReader(conn)
				for {
					line, err := r.ReadString('\n')
					if err != nil {
						return
					}
					trimmed := strings.TrimRight(line, "\r\n")
					upper := strings.ToUpper(trimmed)
					switch {
					case strings.HasPrefix(upper, "EHLO"), strings.HasPrefix(upper, "HELO"):
						_, _ = io.WriteString(conn, "250-noauth.smtp.local\r\n250 PIPELINING\r\n")
					case strings.HasPrefix(upper, "AUTH"):
						mu.Lock()
						authAttempted = true
						mu.Unlock()
						_, _ = io.WriteString(conn, "502 5.5.1 Command not implemented\r\n")
					case strings.HasPrefix(upper, "MAIL FROM:"), strings.HasPrefix(upper, "RCPT TO:"):
						_, _ = io.WriteString(conn, "250 2.1.0 Ok\r\n")
					case upper == "DATA":
						_, _ = io.WriteString(conn, "354 End data\r\n")
						for {
							dl, derr := r.ReadString('\n')
							if derr != nil || dl == ".\r\n" || dl == ".\n" {
								break
							}
						}
						mu.Lock()
						delivered++
						mu.Unlock()
						_, _ = io.WriteString(conn, "250 2.0.0 Ok\r\n")
					case upper == "QUIT":
						_, _ = io.WriteString(conn, "221 Bye\r\n")
						return
					default:
						_, _ = io.WriteString(conn, "500 Unknown\r\n")
					}
				}
			}(c)
		}
	}()

	port := ln.Addr().(*net.TCPAddr).Port
	tr := &NetSMTPTransport{HeloDomain: "local.test", Timeout: 3 * time.Second}
	err = tr.Send(
		context.Background(),
		store.Mailbox{
			Email:      "warm@acme.com",
			Provider:   "smtp",
			SMTPHost:   "127.0.0.1",
			SMTPPort:   port,
			SMTPUseTLS: false,
		},
		crypto.MailboxCredentials{Username: "warm@acme.com", Password: "secret-password"},
		SMTPMessage{
			FromEmail: "warm@acme.com",
			ToEmail:   "peer@acme.com",
			RawMIME:   []byte("Subject: Test\r\n\r\nBody\r\n"),
		},
	)
	if err != nil {
		t.Fatalf("expected send without AUTH to succeed, got: %v", err)
	}
	mu.Lock()
	defer mu.Unlock()
	if authAttempted || delivered != 1 {
		t.Fatalf("authAttempted=%v delivered=%d", authAttempted, delivered)
	}
}

