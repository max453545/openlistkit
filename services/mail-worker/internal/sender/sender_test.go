package sender

import (
	"bufio"
	"context"
	"encoding/base64"
	"errors"
	"io"
	"net"
	"net/mail"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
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

func (m *memSenderStore) GetTenantDailySent(_ context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.dailySent[store.TenantRateLimitKey(workspaceID, tenantKey, now)], nil
}

func (m *memSenderStore) IncrTenantDailySent(_ context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	k := store.TenantRateLimitKey(workspaceID, tenantKey, now)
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

type spyTransport struct {
	calls atomic.Int32
	err   error
}

func (s *spyTransport) Send(_ context.Context, _ store.Mailbox, _ crypto.MailboxCredentials, _ SMTPMessage) error {
	s.calls.Add(1)
	return s.err
}

func setupJitterTestFixture(t *testing.T, dailyLimit int) (*memSenderStore, *crypto.Vault, string, string, time.Time) {
	t.Helper()
	vault, err := crypto.NewVaultFromHex("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}
	wsID := "550e8400-e29b-41d4-a716-446655440000"
	mbID := "550e8400-e29b-41d4-a716-446655440099"
	encCreds, err := vault.EncryptCredentials(wsID, crypto.MailboxCredentials{
		Username: "jitter@acme.com",
		Password: "secret-password",
	})
	if err != nil {
		t.Fatalf("EncryptCredentials: %v", err)
	}
	now := time.Date(2026, 12, 14, 15, 0, 0, 0, time.UTC)
	st := newMemSenderStore()
	st.mailboxes[mbID] = store.Mailbox{
		ID:                   mbID,
		WorkspaceID:          wsID,
		Email:                "jitter@acme.com",
		DisplayName:          "Jitter Sender",
		Provider:             "smtp",
		SMTPHost:             "127.0.0.1",
		SMTPPort:             1025,
		SMTPUseTLS:           false,
		EncryptedCredentials: encCreds,
		DailyLimit:           dailyLimit,
		Status:               "active",
		CreatedAt:            now,
	}
	return st, vault, wsID, mbID, now
}

func TestComputeJitterDelay(t *testing.T) {
	t.Run("zero_when_max_non_positive", func(t *testing.T) {
		for _, tc := range []struct {
			min time.Duration
			max time.Duration
		}{
			{0, 0},
			{100 * time.Millisecond, 0},
			{100 * time.Millisecond, -50 * time.Millisecond},
		} {
			eng := &Engine{JitterMin: tc.min, JitterMax: tc.max}
			if got := eng.computeJitterDelay(); got != 0 {
				t.Fatalf("computeJitterDelay(%v, %v) = %v, want 0", tc.min, tc.max, got)
			}
		}
	})

	t.Run("returns_min_when_max_lte_min", func(t *testing.T) {
		for _, tc := range []struct {
			min  time.Duration
			max  time.Duration
			want time.Duration
		}{
			{300 * time.Millisecond, 100 * time.Millisecond, 300 * time.Millisecond},
			{200 * time.Millisecond, 200 * time.Millisecond, 200 * time.Millisecond},
		} {
			eng := &Engine{JitterMin: tc.min, JitterMax: tc.max}
			if got := eng.computeJitterDelay(); got != tc.want {
				t.Fatalf("computeJitterDelay(%v, %v) = %v, want %v", tc.min, tc.max, got, tc.want)
			}
		}
	})

	t.Run("within_inclusive_range", func(t *testing.T) {
		engMin := &Engine{
			JitterMin: 100 * time.Millisecond,
			JitterMax: 300 * time.Millisecond,
			RandIntn:  func(int) int { return 0 },
		}
		if got := engMin.computeJitterDelay(); got != 100*time.Millisecond {
			t.Fatalf("min endpoint = %v, want 100ms", got)
		}

		engMax := &Engine{
			JitterMin: 100 * time.Millisecond,
			JitterMax: 300 * time.Millisecond,
			RandIntn:  func(n int) int { return n - 1 },
		}
		if got := engMax.computeJitterDelay(); got != 300*time.Millisecond {
			t.Fatalf("max endpoint = %v, want 300ms", got)
		}

		engRand := &Engine{
			JitterMin: 100 * time.Millisecond,
			JitterMax: 300 * time.Millisecond,
		}
		for i := 0; i < 50; i++ {
			got := engRand.computeJitterDelay()
			if got < 100*time.Millisecond || got > 300*time.Millisecond {
				t.Fatalf("delay %v outside [100ms, 300ms]", got)
			}
		}
	})
}

func TestSendJitterDisabledSkipsSleep(t *testing.T) {
	port, captured, mu := startCaptureSMTPServer(t)
	st, vault, wsID, mbID, now := setupJitterTestFixture(t, 50)
	mb := st.mailboxes[mbID]
	mb.SMTPPort = port
	st.mailboxes[mbID] = mb

	metrics := &health.Metrics{}
	eng := NewEngine(&config.Config{
		SMTPDefaultHost:     "127.0.0.1",
		SMTPDefaultPort:     port,
		SMTPHeloDomain:      "sender.local",
		SMTPSendJitterMinMS: 0,
		SMTPSendJitterMaxMS: 0,
	}, st, vault, metrics, nil)
	eng.Now = func() time.Time { return now }

	var sleepCalls atomic.Int32
	eng.Sleep = func(_ context.Context, _ time.Duration) error {
		sleepCalls.Add(1)
		return errors.New("Sleep must not be called when jitter is 0/0")
	}

	status, err := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440301",
		WorkspaceID: wsID,
		MailboxID:   mbID,
		ToEmail:     "lead@example.com",
		Subject:     "Zero Jitter",
		BodyText:    "Body",
	})
	if err != nil || status != "sent" {
		t.Fatalf("expected sent, got status=%q err=%v", status, err)
	}
	if sleepCalls.Load() != 0 {
		t.Fatalf("expected Sleep not called, got %d calls", sleepCalls.Load())
	}
	if got := metrics.SendJitterApplied.Load(); got != 0 {
		t.Fatalf("expected SendJitterApplied=0, got %d", got)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(*captured) != 1 {
		t.Fatalf("expected 1 delivered SMTP message, got %d", len(*captured))
	}
}

func TestSendJitterAppliedWithinBoundsAndDelivers(t *testing.T) {
	port, captured, mu := startCaptureSMTPServer(t)
	st, vault, wsID, mbID, now := setupJitterTestFixture(t, 50)
	mb := st.mailboxes[mbID]
	mb.SMTPPort = port
	st.mailboxes[mbID] = mb

	metrics := &health.Metrics{}
	eng := NewEngine(&config.Config{
		SMTPDefaultHost:     "127.0.0.1",
		SMTPDefaultPort:     port,
		SMTPHeloDomain:      "sender.local",
		SMTPSendJitterMinMS: 100,
		SMTPSendJitterMaxMS: 300,
	}, st, vault, metrics, nil)
	eng.Now = func() time.Time { return now }

	if eng.JitterMin != 100*time.Millisecond || eng.JitterMax != 300*time.Millisecond {
		t.Fatalf("unexpected wired jitter bounds: min=%v max=%v", eng.JitterMin, eng.JitterMax)
	}

	var sleepMu sync.Mutex
	var delays []time.Duration
	eng.Sleep = func(_ context.Context, d time.Duration) error {
		sleepMu.Lock()
		delays = append(delays, d)
		sleepMu.Unlock()
		return nil
	}

	jobIDs := []string{
		"550e8400-e29b-41d4-a716-446655440401",
		"550e8400-e29b-41d4-a716-446655440402",
		"550e8400-e29b-41d4-a716-446655440403",
		"550e8400-e29b-41d4-a716-446655440404",
	}
	for i, jid := range jobIDs {
		switch i {
		case 0:
			eng.RandIntn = func(int) int { return 0 }
		case 1:
			eng.RandIntn = func(n int) int { return n - 1 }
		default:
			eng.RandIntn = nil
		}
		status, err := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
			SendJobID:   jid,
			WorkspaceID: wsID,
			MailboxID:   mbID,
			ToEmail:     "lead@example.com",
			Subject:     "Jittered",
			BodyText:    "Body",
		})
		if err != nil || status != "sent" {
			t.Fatalf("job %d: expected sent, got status=%q err=%v", i, status, err)
		}
	}

	sleepMu.Lock()
	defer sleepMu.Unlock()
	if len(delays) != len(jobIDs) {
		t.Fatalf("expected %d Sleep calls, got %d", len(jobIDs), len(delays))
	}
	if delays[0] != 100*time.Millisecond {
		t.Fatalf("expected lower bound 100ms, got %v", delays[0])
	}
	if delays[1] != 300*time.Millisecond {
		t.Fatalf("expected upper bound 300ms, got %v", delays[1])
	}
	for i, d := range delays {
		if d < 100*time.Millisecond || d > 300*time.Millisecond {
			t.Fatalf("delay[%d]=%v outside [100ms, 300ms]", i, d)
		}
	}
	if got := metrics.SendJitterApplied.Load(); got != int64(len(jobIDs)) {
		t.Fatalf("expected SendJitterApplied=%d, got %d", len(jobIDs), got)
	}

	mu.Lock()
	defer mu.Unlock()
	if len(*captured) != len(jobIDs) {
		t.Fatalf("expected %d delivered SMTP messages, got %d", len(jobIDs), len(*captured))
	}
}

func TestSendJitterContextCancelAbortsBeforeSend(t *testing.T) {
	t.Run("default_timer_sleep_deadline_exceeded", func(t *testing.T) {
		st, vault, wsID, mbID, now := setupJitterTestFixture(t, 50)
		metrics := &health.Metrics{}
		spy := &spyTransport{}

		eng := NewEngine(&config.Config{
			SMTPSendJitterMinMS: 5000,
			SMTPSendJitterMaxMS: 5000,
		}, st, vault, metrics, nil)
		eng.Transport = spy
		eng.Now = func() time.Time { return now }

		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
		defer cancel()

		jobID := "550e8400-e29b-41d4-a716-446655440501"
		status, err := eng.ProcessSendJob(ctx, store.SendJobMessage{
			SendJobID:   jobID,
			WorkspaceID: wsID,
			MailboxID:   mbID,
			ToEmail:     "lead@example.com",
			Subject:     "Cancelled",
			BodyText:    "Body",
		})
		if !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("expected context.DeadlineExceeded, got status=%q err=%v", status, err)
		}
		if status != "" {
			t.Fatalf("expected empty status on context abort, got %q", status)
		}
		if spy.calls.Load() != 0 {
			t.Fatalf("expected Transport.Send not called, got %d calls", spy.calls.Load())
		}
		if got := metrics.SendJitterApplied.Load(); got != 0 {
			t.Fatalf("expected SendJitterApplied=0 on cancelled sleep, got %d", got)
		}
		dailySent, _ := st.GetMailboxDailySent(context.Background(), mbID, now)
		if dailySent != 0 {
			t.Fatalf("expected Redis daily sent counter 0, got %d", dailySent)
		}
		st.mu.Lock()
		defer st.mu.Unlock()
		if s, ok := st.statuses[jobID]; ok {
			t.Fatalf("expected send job status untouched, got %q", s)
		}
		if len(st.successCalls) != 0 {
			t.Fatalf("expected no RecordSendSuccess calls, got %d", len(st.successCalls))
		}
	})

	t.Run("explicit_cancel_releases_lock_and_aborts", func(t *testing.T) {
		st, vault, wsID, mbID, now := setupJitterTestFixture(t, 50)
		metrics := &health.Metrics{}
		spy := &spyTransport{}

		eng := NewEngine(&config.Config{
			SMTPSendJitterMinMS: 100,
			SMTPSendJitterMaxMS: 300,
		}, st, vault, metrics, nil)
		eng.Transport = spy
		eng.Now = func() time.Time { return now }

		sleepingCh := make(chan struct{})
		eng.Sleep = func(ctx context.Context, _ time.Duration) error {
			close(sleepingCh)
			<-ctx.Done()
			return ctx.Err()
		}

		ctx, cancel := context.WithCancel(context.Background())
		type result struct {
			status string
			err    error
		}
		doneCh := make(chan result, 1)
		jobID := "550e8400-e29b-41d4-a716-446655440502"
		go func() {
			s, e := eng.ProcessSendJob(ctx, store.SendJobMessage{
				SendJobID:   jobID,
				WorkspaceID: wsID,
				MailboxID:   mbID,
				ToEmail:     "lead@example.com",
				Subject:     "Cancelled",
				BodyText:    "Body",
			})
			doneCh <- result{status: s, err: e}
		}()

		<-sleepingCh
		cancel()

		res := <-doneCh
		if !errors.Is(res.err, context.Canceled) {
			t.Fatalf("expected context.Canceled, got status=%q err=%v", res.status, res.err)
		}
		if res.status != "" {
			t.Fatalf("expected empty status on cancel, got %q", res.status)
		}
		if spy.calls.Load() != 0 {
			t.Fatalf("expected Transport.Send not called, got %d calls", spy.calls.Load())
		}
		dailySent, _ := st.GetMailboxDailySent(context.Background(), mbID, now)
		if dailySent != 0 {
			t.Fatalf("expected Redis daily sent counter 0, got %d", dailySent)
		}
		st.mu.Lock()
		if _, ok := st.statuses[jobID]; ok {
			st.mu.Unlock()
			t.Fatalf("expected cancelled job not marked sent/failed")
		}
		st.mu.Unlock()

		// Confirm the per-mailbox lock was released so subsequent sends succeed cleanly.
		eng.JitterMin = 0
		eng.JitterMax = 0
		status2, err2 := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
			SendJobID:   "550e8400-e29b-41d4-a716-446655440503",
			WorkspaceID: wsID,
			MailboxID:   mbID,
			ToEmail:     "lead2@example.com",
			Subject:     "Followup",
			BodyText:    "Body",
		})
		if err2 != nil || status2 != "sent" {
			t.Fatalf("expected subsequent send to succeed after lock release, got status=%q err=%v", status2, err2)
		}
		if spy.calls.Load() != 1 {
			t.Fatalf("expected 1 Transport.Send call on followup job, got %d", spy.calls.Load())
		}
	})
}

func TestProcessSendJob_TenantDailyLimitEnforced(t *testing.T) {
	now := time.Date(2026, 12, 25, 10, 0, 0, 0, time.UTC)
	wsID := "11111111-1111-1111-1111-111111111111"
	mb1 := "22222222-2222-2222-2222-222222222221"
	mb2 := "22222222-2222-2222-2222-222222222222"

	st := newMemSenderStore()
	st.mailboxes[mb1] = store.Mailbox{
		ID:               mb1,
		WorkspaceID:      wsID,
		Email:            "alex1@outengine-test.com",
		DisplayName:      "Alex 1",
		Status:           "active",
		DailyLimit:       5,
		TenantKey:        "m365-tenant-a",
		TenantDailyLimit: 2,
		CreatedAt:        now.Add(-30 * 24 * time.Hour),
	}
	st.mailboxes[mb2] = store.Mailbox{
		ID:               mb2,
		WorkspaceID:      wsID,
		Email:            "alex2@outengine-test.com",
		DisplayName:      "Alex 2",
		Status:           "active",
		DailyLimit:       5,
		TenantKey:        "m365-tenant-a",
		TenantDailyLimit: 2,
		CreatedAt:        now.Add(-30 * 24 * time.Hour),
	}

	spy := &spyTransport{}
	metrics := &health.Metrics{}
	eng := &Engine{
		Store:     st,
		Transport: spy,
		Metrics:   metrics,
		Now:       func() time.Time { return now },
	}

	// Send 1 via mb1 -> sent (tenant 1/2)
	s1, err := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440601",
		WorkspaceID: wsID,
		MailboxID:   mb1,
		ToEmail:     "lead1@example.com",
		Subject:     "Hello 1",
		BodyText:    "Body 1",
	})
	if err != nil || s1 != "sent" {
		t.Fatalf("expected send 1 to succeed, got status=%q err=%v", s1, err)
	}

	// Send 2 via mb2 -> sent (tenant 2/2)
	s2, err := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440602",
		WorkspaceID: wsID,
		MailboxID:   mb2,
		ToEmail:     "lead2@example.com",
		Subject:     "Hello 2",
		BodyText:    "Body 2",
	})
	if err != nil || s2 != "sent" {
		t.Fatalf("expected send 2 to succeed, got status=%q err=%v", s2, err)
	}

	// Send 3 via mb2 -> skipped_ratelimit (mb2 is only at 1/5, but shared tenant is at 2/2)
	s3, err := eng.ProcessSendJob(context.Background(), store.SendJobMessage{
		SendJobID:   "550e8400-e29b-41d4-a716-446655440603",
		WorkspaceID: wsID,
		MailboxID:   mb2,
		ToEmail:     "lead3@example.com",
		Subject:     "Hello 3",
		BodyText:    "Body 3",
	})
	if err != nil || s3 != "skipped_ratelimit" {
		t.Fatalf("expected send 3 to be skipped_ratelimit by tenant cap, got status=%q err=%v", s3, err)
	}
	if spy.calls.Load() != 2 {
		t.Fatalf("expected 2 Transport.Send calls total, got %d", spy.calls.Load())
	}
	tenantSent, _ := st.GetTenantDailySent(context.Background(), wsID, "m365-tenant-a", now)
	if tenantSent != 2 {
		t.Fatalf("expected tenant daily counter 2, got %d", tenantSent)
	}
}

