package verifier

import (
	"bufio"
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/textproto"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/net/proxy"
)

// DNSResolver abstracts DNS lookups so unit tests can mock MX, A, and TXT records.
type DNSResolver interface {
	LookupMX(ctx context.Context, name string) ([]*net.MX, error)
	LookupHost(ctx context.Context, host string) ([]string, error)
	LookupTXT(ctx context.Context, name string) ([]string, error)
}

// NetResolver uses Go's standard net.Resolver.
type NetResolver struct {
	R *net.Resolver
}

func (n NetResolver) resolver() *net.Resolver {
	if n.R != nil {
		return n.R
	}
	return net.DefaultResolver
}

func (n NetResolver) LookupMX(ctx context.Context, name string) ([]*net.MX, error) {
	return n.resolver().LookupMX(ctx, name)
}

func (n NetResolver) LookupHost(ctx context.Context, host string) ([]string, error) {
	return n.resolver().LookupHost(ctx, host)
}

func (n NetResolver) LookupTXT(ctx context.Context, name string) ([]string, error) {
	return n.resolver().LookupTXT(ctx, name)
}

// Dialer abstracts TCP / SOCKS5 / HTTP proxy connection dialing.
type Dialer interface {
	DialContext(ctx context.Context, network, address string) (net.Conn, error)
}

// BuildDialer constructs a direct Dialer, a SOCKS5 Dialer (via golang.org/x/net/proxy),
// or an HTTP CONNECT Dialer from proxyURL.
func BuildDialer(proxyURL string, timeout time.Duration) (Dialer, error) {
	if timeout <= 0 {
		timeout = 4 * time.Second
	}
	base := &net.Dialer{Timeout: timeout}
	raw := strings.TrimSpace(proxyURL)
	if raw == "" {
		return base, nil
	}

	u, err := url.Parse(raw)
	if err != nil {
		return nil, fmt.Errorf("parse SMTP_VERIFY_PROXY_URL: %w", err)
	}

	switch strings.ToLower(u.Scheme) {
	case "socks5", "socks5h":
		var auth *proxy.Auth
		if u.User != nil {
			pw, _ := u.User.Password()
			auth = &proxy.Auth{
				User:     u.User.Username(),
				Password: pw,
			}
		}
		d, err := proxy.SOCKS5("tcp", u.Host, auth, base)
		if err != nil {
			return nil, fmt.Errorf("build socks5 dialer: %w", err)
		}
		return &socks5ContextDialer{dialer: d}, nil

	case "http", "https":
		return &httpConnectDialer{proxyURL: u, base: base}, nil

	default:
		return nil, fmt.Errorf("unsupported proxy scheme %q", u.Scheme)
	}
}

type socks5ContextDialer struct {
	dialer proxy.Dialer
}

func (s *socks5ContextDialer) DialContext(ctx context.Context, network, addr string) (net.Conn, error) {
	if cd, ok := s.dialer.(proxy.ContextDialer); ok {
		return cd.DialContext(ctx, network, addr)
	}
	type result struct {
		conn net.Conn
		err  error
	}
	ch := make(chan result, 1)
	go func() {
		c, err := s.dialer.Dial(network, addr)
		ch <- result{c, err}
	}()
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case res := <-ch:
		return res.conn, res.err
	}
}

type httpConnectDialer struct {
	proxyURL *url.URL
	base     *net.Dialer
}

func (h *httpConnectDialer) DialContext(ctx context.Context, network, addr string) (net.Conn, error) {
	conn, err := h.base.DialContext(ctx, network, h.proxyURL.Host)
	if err != nil {
		return nil, err
	}
	if dl, ok := ctx.Deadline(); ok {
		_ = conn.SetDeadline(dl)
		defer func() { _ = conn.SetDeadline(time.Time{}) }()
	}

	req := fmt.Sprintf("CONNECT %s HTTP/1.1\r\nHost: %s\r\n", addr, addr)
	if h.proxyURL.User != nil {
		pw, _ := h.proxyURL.User.Password()
		cred := base64.StdEncoding.EncodeToString([]byte(h.proxyURL.User.Username() + ":" + pw))
		req += "Proxy-Authorization: Basic " + cred + "\r\n"
	}
	req += "\r\n"

	if _, err := conn.Write([]byte(req)); err != nil {
		_ = conn.Close()
		return nil, err
	}

	br := bufio.NewReader(conn)
	resp, err := http.ReadResponse(br, &http.Request{Method: http.MethodConnect})
	if err != nil {
		_ = conn.Close()
		return nil, err
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		_ = conn.Close()
		return nil, fmt.Errorf("http proxy CONNECT failed: %s", resp.Status)
	}
	return conn, nil
}

// MXLookupResult contains resolved MX hostnames and the fingerprinted provider.
type MXLookupResult struct {
	Hosts      []string
	MXProvider string
}

// ResolveMX resolves MX records (with RFC 7505 null-MX handling and RFC 5321 A-record fallback)
// and fingerprints mx_provider according to SPEC.md.
func ResolveMX(ctx context.Context, resolver DNSResolver, domain string) (MXLookupResult, error) {
	if resolver == nil {
		resolver = NetResolver{}
	}

	mxs, err := resolver.LookupMX(ctx, domain)
	if err == nil && len(mxs) > 0 {
		sort.SliceStable(mxs, func(i, j int) bool {
			return mxs[i].Pref < mxs[j].Pref
		})
		var hosts []string
		hasNullMX := false
		for _, mx := range mxs {
			h := strings.ToLower(strings.TrimSuffix(strings.TrimSpace(mx.Host), "."))
			if h == "" {
				if mx.Pref == 0 {
					hasNullMX = true
				}
				continue
			}
			hosts = append(hosts, h)
		}
		if len(hosts) > 0 {
			return MXLookupResult{
				Hosts:      hosts,
				MXProvider: FingerprintMXProvider(hosts),
			}, nil
		}
		if hasNullMX {
			return MXLookupResult{Hosts: nil, MXProvider: "none"}, nil
		}
	}

	// RFC 5321 implicit MX fallback to A/AAAA record only when no null-MX existed.
	addrs, hostErr := resolver.LookupHost(ctx, domain)
	if hostErr == nil && len(addrs) > 0 {
		return MXLookupResult{
			Hosts:      []string{strings.ToLower(domain)},
			MXProvider: "custom_smtp",
		}, nil
	}

	if err != nil {
		return MXLookupResult{Hosts: nil, MXProvider: "none"}, err
	}
	return MXLookupResult{Hosts: nil, MXProvider: "none"}, nil
}

// FingerprintMXProvider maps MX hostnames to the canonical SPEC.md mx_provider enum.
func FingerprintMXProvider(hosts []string) string {
	if len(hosts) == 0 {
		return "none"
	}
	for _, raw := range hosts {
		h := strings.ToLower(raw)
		switch {
		case strings.Contains(h, "google.com"), strings.Contains(h, "googlemail.com"):
			return "google_workspace"
		case strings.Contains(h, "outlook.com"), strings.Contains(h, "protection.outlook"), strings.Contains(h, "hotmail.com"):
			return "microsoft_365"
		case strings.Contains(h, "zoho.com"), strings.Contains(h, "zoho.eu"), strings.Contains(h, "zoho.in"), strings.Contains(h, "zohomail"):
			return "zoho"
		case strings.Contains(h, "protonmail.ch"), strings.Contains(h, "proton.me"):
			return "proton"
		case strings.Contains(h, "mimecast.com"):
			return "mimecast"
		case strings.Contains(h, "pphosted.com"), strings.Contains(h, "proofpoint.com"):
			return "proofpoint"
		}
	}
	return "custom_smtp"
}

// MXLimiter enforces per-MX host concurrent probe limits.
type MXLimiter struct {
	limit int
	mu    sync.Mutex
	sems  map[string]chan struct{}
}

// NewMXLimiter constructs a per-MX concurrency limiter.
func NewMXLimiter(limit int) *MXLimiter {
	if limit <= 0 {
		limit = 3
	}
	return &MXLimiter{
		limit: limit,
		sems:  make(map[string]chan struct{}),
	}
}

// Acquire blocks until a slot for mxHost is free or ctx cancels.
func (l *MXLimiter) Acquire(ctx context.Context, mxHost string) (func(), error) {
	if l == nil {
		return func() {}, nil
	}
	key := strings.ToLower(strings.TrimSpace(mxHost))
	l.mu.Lock()
	ch, ok := l.sems[key]
	if !ok {
		ch = make(chan struct{}, l.limit)
		l.sems[key] = ch
	}
	l.mu.Unlock()

	select {
	case ch <- struct{}{}:
		return func() { <-ch }, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

// RecipientProbe holds the SMTP RCPT TO response for a single address.
type RecipientProbe struct {
	Email   string
	Code    int
	Message string
}

// SMTPProbeResult captures the handshake banner and per-recipient RCPT TO results.
type SMTPProbeResult struct {
	Banner     string
	SessionErr int // non-zero if 220/EHLO/MAIL FROM itself returned 4xx/5xx
	SessionMsg string
	Recipients []RecipientProbe
	IsTimeout  bool
	Err        error
}

// ProbeSMTP dials mxHost:port and executes 220 -> EHLO -> MAIL FROM -> RCPT TO -> QUIT.
func ProbeSMTP(
	ctx context.Context,
	dialer Dialer,
	mxHost string,
	port int,
	heloDomain string,
	probeFrom string,
	recipients []string,
) SMTPProbeResult {
	if dialer == nil {
		dialer = &net.Dialer{Timeout: 4 * time.Second}
	}
	if port <= 0 {
		port = 25
	}
	if heloDomain == "" {
		heloDomain = "verifier.openlistkit.local"
	}
	if probeFrom == "" {
		probeFrom = "verify@openlistkit.local"
	}

	addr := net.JoinHostPort(mxHost, strconv.Itoa(port))
	conn, err := dialer.DialContext(ctx, "tcp", addr)
	if err != nil {
		return SMTPProbeResult{
			IsTimeout: isTimeoutErr(err),
			Err:       err,
		}
	}
	defer func() { _ = conn.Close() }()

	if dl, ok := ctx.Deadline(); ok {
		_ = conn.SetDeadline(dl)
	} else {
		_ = conn.SetDeadline(time.Now().Add(5 * time.Second))
	}

	tp := textproto.NewConn(conn)
	defer func() { _ = tp.Close() }()

	// 1. Read greeting banner (expect 220).
	code, msg, err := readSMTPResp(tp)
	if err != nil {
		return SMTPProbeResult{IsTimeout: isTimeoutErr(err), Err: err}
	}
	banner := msg
	if code < 200 || code >= 300 {
		return SMTPProbeResult{Banner: banner, SessionErr: code, SessionMsg: msg}
	}

	// 2. EHLO (with HELO fallback on 500/502).
	code, msg, err = smtpCmd(tp, "EHLO %s", heloDomain)
	if err != nil {
		return SMTPProbeResult{Banner: banner, IsTimeout: isTimeoutErr(err), Err: err}
	}
	if code == 500 || code == 502 {
		code, msg, err = smtpCmd(tp, "HELO %s", heloDomain)
		if err != nil {
			return SMTPProbeResult{Banner: banner, IsTimeout: isTimeoutErr(err), Err: err}
		}
	}
	if code < 200 || code >= 300 {
		return SMTPProbeResult{Banner: banner, SessionErr: code, SessionMsg: msg}
	}

	// 3. MAIL FROM.
	code, msg, err = smtpCmd(tp, "MAIL FROM:<%s>", probeFrom)
	if err != nil {
		return SMTPProbeResult{Banner: banner, IsTimeout: isTimeoutErr(err), Err: err}
	}
	if code < 200 || code >= 300 {
		return SMTPProbeResult{Banner: banner, SessionErr: code, SessionMsg: msg}
	}

	// 4. RCPT TO for each recipient.
	results := make([]RecipientProbe, 0, len(recipients))
	for _, rcpt := range recipients {
		code, msg, err = smtpCmd(tp, "RCPT TO:<%s>", rcpt)
		if err != nil {
			return SMTPProbeResult{
				Banner:     banner,
				Recipients: results,
				IsTimeout:  isTimeoutErr(err),
				Err:        err,
			}
		}
		results = append(results, RecipientProbe{
			Email:   rcpt,
			Code:    code,
			Message: msg,
		})
	}

	// 5. Best-effort QUIT.
	_, _, _ = smtpCmd(tp, "QUIT")

	return SMTPProbeResult{
		Banner:     banner,
		Recipients: results,
	}
}

func smtpCmd(tp *textproto.Conn, format string, args ...any) (int, string, error) {
	if _, err := tp.Cmd(format, args...); err != nil {
		return 0, "", err
	}
	return readSMTPResp(tp)
}

func readSMTPResp(tp *textproto.Conn) (int, string, error) {
	code, msg, err := tp.ReadResponse(-1)
	return code, strings.TrimSpace(msg), err
}

func isTimeoutErr(err error) bool {
	if err == nil {
		return false
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return true
	}
	var ne net.Error
	return errors.As(err, &ne) && ne.Timeout()
}
