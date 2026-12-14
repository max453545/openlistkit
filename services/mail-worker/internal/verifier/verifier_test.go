package verifier

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
	"github.com/redis/go-redis/v9"
)

type mockDNS struct {
	mx   map[string][]*net.MX
	host map[string][]string
	txt  map[string][]string
}

func (m *mockDNS) LookupMX(_ context.Context, name string) ([]*net.MX, error) {
	if recs, ok := m.mx[strings.ToLower(name)]; ok {
		return recs, nil
	}
	return nil, &net.DNSError{Err: "no such host", Name: name, IsNotFound: true}
}

func (m *mockDNS) LookupHost(_ context.Context, host string) ([]string, error) {
	if addrs, ok := m.host[strings.ToLower(host)]; ok {
		return addrs, nil
	}
	return nil, &net.DNSError{Err: "no such host", Name: host, IsNotFound: true}
}

func (m *mockDNS) LookupTXT(_ context.Context, name string) ([]string, error) {
	if txts, ok := m.txt[strings.ToLower(name)]; ok {
		return txts, nil
	}
	return nil, nil
}

type memStore struct {
	mu       sync.Mutex
	catchall map[string]store.CatchAllCacheEntry
	greylist []store.GreylistEntry
	records  []store.VerificationRecord
	running  []string
}

func newMemStore() *memStore {
	return &memStore{catchall: make(map[string]store.CatchAllCacheEntry)}
}

func (m *memStore) GetCatchAllCache(_ context.Context, domain string) (*store.CatchAllCacheEntry, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if e, ok := m.catchall[strings.ToLower(domain)]; ok {
		cp := e
		return &cp, nil
	}
	return nil, nil
}

func (m *memStore) SetCatchAllCache(_ context.Context, domain string, entry store.CatchAllCacheEntry) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.catchall[strings.ToLower(domain)] = entry
	return nil
}

func (m *memStore) EnqueueGreylistRetry(_ context.Context, entry store.GreylistEntry, _ time.Time) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.greylist = append(m.greylist, entry)
	return nil
}

func (m *memStore) SaveVerificationOutcome(_ context.Context, rec store.VerificationRecord) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.records = append(m.records, rec)
	return nil
}

func (m *memStore) MarkJobRunning(_ context.Context, _ string, jobID string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.running = append(m.running, jobID)
	return nil
}

type mockSMTPServer struct {
	ln       net.Listener
	port     int
	handler  func(rcpt string) (int, string)
	maxConns atomic.Int32
	curConns atomic.Int32
}

func startMockSMTP(t *testing.T, handler func(rcpt string) (int, string)) *mockSMTPServer {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen mock smtp: %v", err)
	}
	srv := &mockSMTPServer{
		ln:      ln,
		port:    ln.Addr().(*net.TCPAddr).Port,
		handler: handler,
	}
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go srv.serveConn(c)
		}
	}()
	t.Cleanup(func() { _ = ln.Close() })
	return srv
}

func (s *mockSMTPServer) serveConn(c net.Conn) {
	defer func() { _ = c.Close() }()

	_, _ = io.WriteString(c, "220 mock.smtp.local ESMTP MockSMTP\r\n")
	sc := bufio.NewScanner(c)
	for sc.Scan() {
		line := sc.Text()
		upper := strings.ToUpper(line)
		switch {
		case strings.HasPrefix(upper, "EHLO"), strings.HasPrefix(upper, "HELO"):
			_, _ = io.WriteString(c, "250-mock.smtp.local\r\n250 OK\r\n")
		case strings.HasPrefix(upper, "MAIL FROM:"):
			_, _ = io.WriteString(c, "250 2.1.0 Ok\r\n")
		case strings.HasPrefix(upper, "RCPT TO:"):
			cur := s.curConns.Add(1)
			for {
				prev := s.maxConns.Load()
				if cur <= prev || s.maxConns.CompareAndSwap(prev, cur) {
					break
				}
			}
			time.Sleep(25 * time.Millisecond)
			s.curConns.Add(-1)

			rcpt := strings.TrimSpace(line[len("RCPT TO:"):])
			rcpt = strings.TrimPrefix(strings.TrimSuffix(rcpt, ">"), "<")
			code, msg := s.handler(strings.ToLower(rcpt))
			_, _ = fmt.Fprintf(c, "%d %s\r\n", code, msg)
		case strings.HasPrefix(upper, "QUIT"):
			_, _ = io.WriteString(c, "221 2.0.0 Bye\r\n")
			return
		default:
			_, _ = io.WriteString(c, "502 5.5.1 Unrecognized command\r\n")
		}
	}
}

func startMockSOCKS5Proxy(t *testing.T) (addr string, dialCount *atomic.Int32) {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen socks5: %v", err)
	}
	count := &atomic.Int32{}
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func(client net.Conn) {
				defer func() { _ = client.Close() }()
				buf := make([]byte, 258)
				if _, err := io.ReadFull(client, buf[:2]); err != nil || buf[0] != 0x05 {
					return
				}
				nMethods := int(buf[1])
				if _, err := io.ReadFull(client, buf[:nMethods]); err != nil {
					return
				}
				// Reply: no authentication required (0x00)
				_, _ = client.Write([]byte{0x05, 0x00})

				// Read SOCKS5 request header: VER CMD RSV ATYP
				if _, err := io.ReadFull(client, buf[:4]); err != nil || buf[1] != 0x01 {
					return
				}
				var targetHost string
				switch buf[3] {
				case 0x01: // IPv4
					if _, err := io.ReadFull(client, buf[:4]); err != nil {
						return
					}
					targetHost = net.IP(buf[:4]).String()
				case 0x03: // Domain
					if _, err := io.ReadFull(client, buf[:1]); err != nil {
						return
					}
					dlen := int(buf[0])
					if _, err := io.ReadFull(client, buf[:dlen]); err != nil {
						return
					}
					targetHost = string(buf[:dlen])
				default:
					return
				}
				if _, err := io.ReadFull(client, buf[:2]); err != nil {
					return
				}
				port := binary.BigEndian.Uint16(buf[:2])
				target, err := net.DialTimeout("tcp", net.JoinHostPort(targetHost, strconv.Itoa(int(port))), 3*time.Second)
				if err != nil {
					_, _ = client.Write([]byte{0x05, 0x05, 0x00, 0x01, 0, 0, 0, 0, 0, 0})
					return
				}
				defer func() { _ = target.Close() }()
				count.Add(1)
				_, _ = client.Write([]byte{0x05, 0x00, 0x00, 0x01, 0, 0, 0, 0, 0, 0})

				var wg sync.WaitGroup
				wg.Add(2)
				go func() { defer wg.Done(); _, _ = io.Copy(target, client) }()
				go func() { defer wg.Done(); _, _ = io.Copy(client, target) }()
				wg.Wait()
			}(c)
		}
	}()
	t.Cleanup(func() { _ = ln.Close() })
	return ln.Addr().String(), count
}

func TestStage1AndMXFingerprinting(t *testing.T) {
	dns := &mockDNS{
		txt: map[string][]string{
			"acme.com":        {"v=spf1 include:_spf.google.com ~all"},
			"_dmarc.acme.com": {"v=DMARC1; p=reject;"},
		},
	}
	s1 := RunStage1(context.Background(), dns, "  Alice.Smith@ACME.com ")
	if !s1.SyntaxValid || s1.NormalizedEmail != "alice.smith@acme.com" || s1.IsDisposable || s1.IsRoleBased {
		t.Fatalf("unexpected stage1 result: %+v", s1)
	}
	if !s1.HasSPF || !s1.HasDMARC {
		t.Fatalf("expected SPF and DMARC true, got spf=%v dmarc=%v", s1.HasSPF, s1.HasDMARC)
	}

	if bad := RunStage1(context.Background(), dns, "not-an-email"); bad.SyntaxValid {
		t.Fatal("expected bad syntax")
	}
	if disp := RunStage1(context.Background(), dns, "user@sub.mailinator.com"); !disp.IsDisposable {
		t.Fatal("expected disposable domain detection")
	}
	if role := RunStage1(context.Background(), dns, "support+vip@acme.com"); !role.IsRoleBased {
		t.Fatal("expected role account detection")
	}

	cases := map[string]string{
		"aspmx.l.google.com":                 "google_workspace",
		"acme-com.mail.protection.outlook.com": "microsoft_365",
		"mx.zoho.com":                        "zoho",
		"mail.protonmail.ch":                 "proton",
		"us-smtp-inbound-1.mimecast.com":     "mimecast",
		"mxa-001.gslb.pphosted.com":          "proofpoint",
		"mail.acme.com":                      "custom_smtp",
	}
	for host, want := range cases {
		if got := FingerprintMXProvider([]string{host}); got != want {
			t.Fatalf("FingerprintMXProvider(%q) = %q, want %q", host, got, want)
		}
	}
	if got := FingerprintMXProvider(nil); got != "none" {
		t.Fatalf("expected none for empty hosts, got %q", got)
	}
}

func TestThreeStagePipelineWithMockSMTPAndCatchAllPlugin(t *testing.T) {
	smtpSrv := startMockSMTP(t, func(rcpt string) (int, string) {
		switch {
		case rcpt == "valid@acme.test" || rcpt == "info@acme.test":
			return 250, "2.1.5 Recipient OK"
		case rcpt == "missing@acme.test":
			return 550, "5.1.1 User unknown"
		case rcpt == "greylist@acme.test":
			return 451, "4.7.1 Greylisted, try again later"
		case strings.HasSuffix(rcpt, "@catchall.test"):
			return 250, "2.1.5 Catch-all accepted"
		case strings.HasPrefix(rcpt, "olvk-") && strings.HasSuffix(rcpt, "@acme.test"):
			return 550, "5.1.1 Random alias rejected"
		default:
			return 550, "5.1.1 Unknown"
		}
	})

	dns := &mockDNS{
		mx: map[string][]*net.MX{
			"acme.test":     {{Host: "127.0.0.1.", Pref: 10}},
			"catchall.test": {{Host: "127.0.0.1.", Pref: 10}},
			"nullmx.test":   {{Host: ".", Pref: 0}},
		},
		txt: map[string][]string{
			"acme.test":        {"v=spf1 -all"},
			"_dmarc.acme.test": {"v=DMARC1; p=none;"},
		},
	}

	extSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]string{"result": "deliverable"})
	}))
	defer extSrv.Close()

	st := newMemStore()
	metrics := &health.Metrics{}
	eng := &Engine{
		Store:          st,
		Resolver:       dns,
		MXLimiter:      NewMXLimiter(2),
		ExternalPlugin: NewExternalCatchAllPlugin("bounceban", "bb-key", extSrv.URL),
		Metrics:        metrics,
		HeloDomain:     "verifier.test",
		ProbeFrom:      "probe@verifier.test",
		SMTPPort:       smtpSrv.port,
		Timeout:        3 * time.Second,
		Mode:           "live",
	}

	ctx := context.Background()

	// 1. Valid non-catch-all (250)
	out, err := eng.Verify(ctx, VerifyJob{WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "valid@acme.test"})
	if err != nil || out.Deferred || out.Record.Status != "valid" || out.Record.SubStatus != "smtp_250" || out.Record.Score != 95 {
		t.Fatalf("expected valid smtp_250, got %+v err=%v", out, err)
	}

	// 2. Role account (250) -> risky / role_account
	out, err = eng.Verify(ctx, VerifyJob{WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "info@acme.test"})
	if err != nil || out.Record.Status != "risky" || out.Record.SubStatus != "role_account" || !out.Record.IsRoleBased {
		t.Fatalf("expected risky role_account, got %+v err=%v", out, err)
	}

	// 3. Invalid 550
	out, err = eng.Verify(ctx, VerifyJob{WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "missing@acme.test"})
	if err != nil || out.Record.Status != "invalid" || out.Record.SubStatus != "smtp_550" || out.Record.SMTPCode != 550 {
		t.Fatalf("expected invalid smtp_550, got %+v err=%v", out, err)
	}

	// 4. Greylist 451 -> deferred on attempt 1, unknown/greylisted on attempt 4
	out, err = eng.Verify(ctx, VerifyJob{
		JobID: "550e8400-e29b-41d4-a716-446655440099", WorkspaceID: "550e8400-e29b-41d4-a716-446655440000",
		Email: "greylist@acme.test", Attempt: 1,
	})
	if err != nil || !out.Deferred || len(st.greylist) != 1 || st.greylist[0].Attempt != 2 {
		t.Fatalf("expected greylist retry attempt=2, got out=%+v greylist=%+v err=%v", out, st.greylist, err)
	}
	out4, err := eng.Verify(ctx, VerifyJob{
		WorkspaceID: "550e8400-e29b-41d4-a716-446655440000",
		Email:       "greylist@acme.test", Attempt: 4,
	})
	if err != nil || out4.Deferred || out4.Record.Status != "unknown" || out4.Record.SubStatus != "greylisted" || out4.Record.Score != 40 {
		t.Fatalf("expected exhausted greylist unknown/40, got %+v err=%v", out4, err)
	}

	// 5. Catch-all detection without external plugin -> catch_all (65)
	outCA, err := eng.Verify(ctx, VerifyJob{
		WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "ceo@catchall.test", AllowExternalPlugin: false,
	})
	if err != nil || outCA.Record.Status != "catch_all" || !outCA.Record.IsCatchAll || outCA.Record.Score != 65 {
		t.Fatalf("expected catch_all score 65, got %+v err=%v", outCA, err)
	}

	// 6. Catch-all cache hit + external plugin enabled -> valid (92, external_plugin_used=true)
	outExt, err := eng.Verify(ctx, VerifyJob{
		WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "founder@catchall.test", AllowExternalPlugin: true,
	})
	if err != nil || outExt.Record.Status != "valid" || !outExt.Record.ExternalPluginUsed || !outExt.Record.IsCatchAll {
		t.Fatalf("expected external plugin valid override, got %+v err=%v", outExt, err)
	}

	// 7. Null MX -> invalid / no_mx
	outNull, err := eng.Verify(ctx, VerifyJob{WorkspaceID: "550e8400-e29b-41d4-a716-446655440000", Email: "bob@nullmx.test"})
	if err != nil || outNull.Record.Status != "invalid" || outNull.Record.SubStatus != "no_mx" {
		t.Fatalf("expected no_mx invalid, got %+v err=%v", outNull, err)
	}
}

func TestSOCKS5ProxyDialerAndPerMXConcurrencyLimit(t *testing.T) {
	proxyAddr, proxyDials := startMockSOCKS5Proxy(t)
	smtpSrv := startMockSMTP(t, func(rcpt string) (int, string) {
		if strings.HasPrefix(rcpt, "olvk-") {
			return 550, "5.1.1 No such user"
		}
		return 250, "2.1.5 OK"
	})

	dialer, err := BuildDialer("socks5://"+proxyAddr, 3*time.Second)
	if err != nil {
		t.Fatalf("BuildDialer: %v", err)
	}
	dns := &mockDNS{
		mx: map[string][]*net.MX{
			"proxied.test": {{Host: "127.0.0.1.", Pref: 10}},
		},
	}
	st := newMemStore()
	eng := &Engine{
		Store:      st,
		Resolver:   dns,
		Dialer:     dialer,
		MXLimiter:  NewMXLimiter(2),
		HeloDomain: "verifier.test",
		ProbeFrom:  "probe@verifier.test",
		SMTPPort:   smtpSrv.port,
		Timeout:    3 * time.Second,
		Mode:       "live",
	}

	var wg sync.WaitGroup
	for i := 0; i < 6; i++ {
		wg.Add(1)
		go func(idx int) {
			defer wg.Done()
			out, err := eng.Verify(context.Background(), VerifyJob{
				WorkspaceID: "550e8400-e29b-41d4-a716-446655440000",
				Email:       fmt.Sprintf("user%d@proxied.test", idx),
			})
			if err != nil || out.Record.Status != "valid" {
				t.Errorf("verify via socks5 failed: out=%+v err=%v", out, err)
			}
		}(i)
	}
	wg.Wait()

	if proxyDials.Load() == 0 {
		t.Fatal("expected SOCKS5 proxy dial count > 0")
	}
	if maxSeen := smtpSrv.maxConns.Load(); maxSeen > 2 {
		t.Fatalf("per-MX concurrency limit exceeded: max concurrent = %d, want <= 2", maxSeen)
	}
}

func TestGreylistBackoffAndRedisRequeue(t *testing.T) {
	if d, ok := GreylistDelay(1); !ok || d != 60*time.Second {
		t.Fatalf("attempt 1 delay = %v,%v", d, ok)
	}
	if d, ok := GreylistDelay(2); !ok || d != 300*time.Second {
		t.Fatalf("attempt 2 delay = %v,%v", d, ok)
	}
	if d, ok := GreylistDelay(3); !ok || d != 900*time.Second {
		t.Fatalf("attempt 3 delay = %v,%v", d, ok)
	}
	if _, ok := GreylistDelay(4); ok {
		t.Fatal("attempt 4 should stop retrying")
	}

	rdb, err := store.NewRedisStore("redis://localhost:6379/15")
	if err != nil {
		t.Skip("redis unavailable")
	}
	defer func() { _ = rdb.Close() }()
	ctx := context.Background()
	if err := rdb.Ping(ctx); err != nil {
		t.Skip("redis ping failed:", err)
	}
	_ = rdb.Client().Del(ctx, store.ZSetGreylistRetry, store.StreamVerifyJobs).Err()

	now := time.Now().UTC()
	due := store.GreylistEntry{JobID: "job-due", WorkspaceID: "ws-1", Email: "due@acme.com", Attempt: 2}
	future := store.GreylistEntry{JobID: "job-future", WorkspaceID: "ws-1", Email: "future@acme.com", Attempt: 2}
	if err := rdb.EnqueueGreylistRetry(ctx, due, now.Add(-5*time.Second)); err != nil {
		t.Fatalf("EnqueueGreylistRetry due: %v", err)
	}
	if err := rdb.EnqueueGreylistRetry(ctx, future, now.Add(60*time.Second)); err != nil {
		t.Fatalf("EnqueueGreylistRetry future: %v", err)
	}

	claimAndRequeueGreylist(ctx, rdb, now, nil)

	rem, _ := rdb.Client().ZCard(ctx, store.ZSetGreylistRetry).Result()
	if rem != 1 {
		t.Fatalf("expected 1 remaining future greylist entry, got %d", rem)
	}
	msgs, err := rdb.Client().XRange(ctx, store.StreamVerifyJobs, "-", "+").Result()
	if err != nil || len(msgs) != 1 || msgs[0].Values["email"] != "due@acme.com" || msgs[0].Values["attempt"] != "2" {
		t.Fatalf("unexpected requeued verify_jobs: %+v err=%v", msgs, err)
	}
	_ = rdb.Client().Del(ctx, store.ZSetGreylistRetry, store.StreamVerifyJobs).Err()
	_ = redis.Nil
}
