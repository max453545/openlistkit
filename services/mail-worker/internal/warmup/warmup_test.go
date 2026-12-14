package warmup

import (
	"bytes"
	"context"
	"net"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapserver"
	"github.com/emersion/go-imap/v2/imapserver/imapmemserver"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	olimap "github.com/openlistkit/openlistkit/services/mail-worker/internal/imap"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

type bytesLiteral struct {
	*bytes.Reader
	size int64
}

func (b bytesLiteral) Size() int64 { return b.size }

type memWarmupStore struct {
	mu           sync.Mutex
	pool         []store.WarmupMailbox
	warmupSent   map[string]int
	redisSent    map[string]int64
	enqueued     []store.WarmupEnqueueParams
	pushed       []store.SendJobMessage
	inboundLogs  []string
	mailboxesMap map[string]store.Mailbox
	configsMap   map[string]store.WarmupConfig
}

func newMemWarmupStore() *memWarmupStore {
	return &memWarmupStore{
		warmupSent:   make(map[string]int),
		redisSent:    make(map[string]int64),
		mailboxesMap: make(map[string]store.Mailbox),
		configsMap:   make(map[string]store.WarmupConfig),
	}
}

func (m *memWarmupStore) ListWarmupEnabledMailboxes(_ context.Context) ([]store.WarmupMailbox, error) {
	return m.pool, nil
}
func (m *memWarmupStore) CountTodayWarmupSent(_ context.Context, _, mailboxID string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.warmupSent[mailboxID], nil
}
func (m *memWarmupStore) GetMailboxDailySent(_ context.Context, mailboxID string, _ time.Time) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.redisSent[mailboxID], nil
}
func (m *memWarmupStore) EnqueueWarmupSend(_ context.Context, params store.WarmupEnqueueParams) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.enqueued = append(m.enqueued, params)
	m.warmupSent[params.MailboxID]++
	return nil
}
func (m *memWarmupStore) PushSendJob(_ context.Context, job store.SendJobMessage) (string, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.pushed = append(m.pushed, job)
	return "1-0", nil
}
func (m *memWarmupStore) RecordWarmupInboundLog(_ context.Context, _, mbID, _, _, rfcMsgID, status string, _ map[string]any) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.inboundLogs = append(m.inboundLogs, mbID+":"+rfcMsgID+":"+status)
	return nil
}
func (m *memWarmupStore) FindMailboxByEmailInWorkspace(_ context.Context, wsID, email string) (*store.Mailbox, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if mb, ok := m.mailboxesMap[wsID+":"+strings.ToLower(email)]; ok {
		cp := mb
		return &cp, nil
	}
	return nil, nil
}
func (m *memWarmupStore) GetWarmupConfig(_ context.Context, _, mailboxID string) (*store.WarmupConfig, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if cfg, ok := m.configsMap[mailboxID]; ok {
		cp := cfg
		return &cp, nil
	}
	return nil, nil
}

func TestWarmupRingWorkspaceIsolationAndSharedRateLimit(t *testing.T) {
	mbA1 := store.WarmupMailbox{
		Mailbox: store.Mailbox{ID: "mb-a1", WorkspaceID: "ws-a", Email: "a1@a.com", DailyLimit: 10, Status: "active", WarmupEnabled: true},
		Config:  store.WarmupConfig{Enabled: true, CurrentDailyCap: 5, ReplyRatePercent: 100, WarmupTag: "OLK-WARMUP"},
	}
	mbA2 := store.WarmupMailbox{
		Mailbox: store.Mailbox{ID: "mb-a2", WorkspaceID: "ws-a", Email: "a2@a.com", DailyLimit: 10, Status: "active", WarmupEnabled: true},
		Config:  store.WarmupConfig{Enabled: true, CurrentDailyCap: 5, ReplyRatePercent: 100, WarmupTag: "OLK-WARMUP"},
	}
	mbB1 := store.WarmupMailbox{
		Mailbox: store.Mailbox{ID: "mb-b1", WorkspaceID: "ws-b", Email: "b1@b.com", DailyLimit: 10, Status: "active", WarmupEnabled: true},
		Config:  store.WarmupConfig{Enabled: true, CurrentDailyCap: 5, ReplyRatePercent: 100, WarmupTag: "OLK-WARMUP"},
	}

	pool := []store.WarmupMailbox{mbA1, mbA2, mbB1}

	// Workspace A must only pair with Workspace A peer; Workspace B (only 1 mailbox) must not cross into Workspace A.
	peerA, ok := SelectPeerMailbox(mbA1, pool, 0)
	if !ok || peerA.Mailbox.ID != "mb-a2" {
		t.Fatalf("expected mb-a2 peer, got %+v ok=%v", peerA.Mailbox.ID, ok)
	}
	if _, ok := SelectPeerMailbox(mbB1, pool, 0); ok {
		t.Fatal("expected no peer for single-mailbox workspace ws-b")
	}

	// Shared ratelimit:inbox ceiling (10 total - 9 campaign sends = 1 remaining even though warmup cap is 5).
	if rem := WarmupDailyBudget(mbA1.Mailbox, mbA1.Config, 9, 0); rem != 1 {
		t.Fatalf("expected 1 remaining budget, got %d", rem)
	}
	if rem := WarmupDailyBudget(mbA1.Mailbox, mbA1.Config, 10, 0); rem != 0 {
		t.Fatalf("expected 0 remaining when campaign exhausted daily limit, got %d", rem)
	}

	// Single-hop auto-reply loop prevention.
	if !ShouldAutoReply(100, "", "<msg-1>") {
		t.Fatal("expected auto-reply on first hop")
	}
	if ShouldAutoReply(100, "<parent>", "<msg-2>") {
		t.Fatal("expected no auto-reply when In-Reply-To is already set")
	}
}

func TestIMAPSpamFolderRescueAndWarmupTick(t *testing.T) {
	memSrv := imapmemserver.New()
	user := imapmemserver.NewUser("warm@acme.com", "pw123")
	memSrv.AddUser(user)
	_ = user.Create("INBOX", nil)
	if err := user.Create("Junk", nil); err != nil {
		t.Fatalf("Create Junk: %v", err)
	}

	warmupMsg := []byte("From: peer@acme.com\r\nTo: warm@acme.com\r\nSubject: [OLK-WARMUP] Sync\r\nMessage-ID: <wu-spam-1@acme.com>\r\nX-OpenListKit-Warmup: OLK-WARMUP\r\n\r\nChecking in.\r\n")
	normalSpam := []byte("From: spammer@bad.com\r\nTo: warm@acme.com\r\nSubject: Buy cheap stuff\r\nMessage-ID: <junk-99@bad.com>\r\n\r\nSpam body\r\n")

	if _, err := user.Append("Junk", bytesLiteral{bytes.NewReader(warmupMsg), int64(len(warmupMsg))}, &imap.AppendOptions{}); err != nil {
		t.Fatalf("Append warmup to Junk: %v", err)
	}
	if _, err := user.Append("Junk", bytesLiteral{bytes.NewReader(normalSpam), int64(len(normalSpam))}, &imap.AppendOptions{}); err != nil {
		t.Fatalf("Append normal spam to Junk: %v", err)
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
	enc, _ := vault.EncryptCredentials(wsID, crypto.MailboxCredentials{Username: "warm@acme.com", Password: "pw123"})

	mb1 := store.Mailbox{
		ID:                   "mb-warm-1",
		WorkspaceID:          wsID,
		Email:                "warm@acme.com",
		Provider:             "smtp",
		IMAPHost:             host,
		IMAPPort:             port,
		IMAPUseTLS:           false,
		EncryptedCredentials: enc,
		DailyLimit:           20,
		WarmupEnabled:        true,
		Status:               "active",
	}
	mb2 := store.Mailbox{
		ID:            "mb-warm-2",
		WorkspaceID:   wsID,
		Email:         "peer@acme.com",
		Provider:      "mailpit",
		DailyLimit:    20,
		WarmupEnabled: true,
		Status:        "active",
	}

	st := newMemWarmupStore()
	cfg1 := store.WarmupConfig{Enabled: true, DailyTarget: 20, RampIncrement: 2, CurrentDailyCap: 5, ReplyRatePercent: 100, WarmupTag: "OLK-WARMUP"}
	cfg2 := store.WarmupConfig{Enabled: true, DailyTarget: 20, RampIncrement: 2, CurrentDailyCap: 5, ReplyRatePercent: 100, WarmupTag: "OLK-WARMUP"}
	st.pool = []store.WarmupMailbox{{Mailbox: mb1, Config: cfg1}, {Mailbox: mb2, Config: cfg2}}
	st.mailboxesMap[wsID+":warm@acme.com"] = mb1
	st.mailboxesMap[wsID+":peer@acme.com"] = mb2
	st.configsMap[mb1.ID] = cfg1
	st.configsMap[mb2.ID] = cfg2

	metrics := &health.Metrics{}
	eng := &Engine{
		Store:   st,
		Vault:   vault,
		Metrics: metrics,
		Rescuer: RescueSpamForMailbox,
		Now:     func() time.Time { return time.Date(2026, 12, 14, 10, 0, 0, 0, time.UTC) },
	}

	if err := eng.Tick(context.Background()); err != nil {
		t.Fatalf("Tick: %v", err)
	}

	if metrics.WarmupRescues.Load() != 1 {
		t.Fatalf("expected 1 spam rescue, got %d", metrics.WarmupRescues.Load())
	}
	if len(st.pushed) != 2 {
		t.Fatalf("expected 2 ring warmup sends pushed, got %d", len(st.pushed))
	}

	// Verify INBOX now contains the rescued warmup message with \Flagged, and Junk has only the non-warmup spam.
	client, err := olimap.DialAndAuth(context.Background(), mb1, crypto.MailboxCredentials{Username: "warm@acme.com", Password: "pw123"}, false, nil)
	if err != nil {
		t.Fatalf("DialAndAuth verify rescue: %v", err)
	}
	defer func() {
		_ = client.Logout().Wait()
		_ = client.Close()
	}()

	inboxMsgs, err := olimap.FetchUnseenMessages(client, "INBOX")
	if err != nil || len(inboxMsgs) != 1 {
		t.Fatalf("expected 1 rescued message in INBOX, got %d err=%v", len(inboxMsgs), err)
	}

	var seqSet imap.SeqSet
	seqSet.AddNum(1)
	fetched, err := client.Fetch(seqSet, &imap.FetchOptions{Flags: true}).Collect()
	if err != nil || len(fetched) != 1 {
		t.Fatalf("fetch INBOX flags: %v", err)
	}
	hasFlagged := false
	for _, fl := range fetched[0].Flags {
		if fl == imap.FlagFlagged {
			hasFlagged = true
		}
	}
	if !hasFlagged {
		t.Fatalf("expected \\Flagged on rescued warmup message, got %v", fetched[0].Flags)
	}

	junkMsgs, err := olimap.FetchUnseenMessages(client, "Junk")
	if err != nil || len(junkMsgs) != 1 {
		t.Fatalf("expected 1 non-warmup message remaining in Junk, got %d err=%v", len(junkMsgs), err)
	}

	// Verify HandleInboundWarmup logs landed_inbox and schedules threaded warmup reply.
	eng.HandleInboundWarmup(context.Background(), mb1, &olimap.ParsedInbound{
		EventType:    "warmup_reply",
		FromEmail:    "peer@acme.com",
		ToEmail:      "warm@acme.com",
		Subject:      "[OLK-WARMUP] Sync",
		RFCMessageID: "<wu-in-1@acme.com>",
	})
	if len(st.pushed) != 3 || st.pushed[2].InReplyTo != "<wu-in-1@acme.com>" || !st.pushed[2].IsWarmup {
		t.Fatalf("expected threaded warmup reply pushed, got %+v", st.pushed)
	}
}
