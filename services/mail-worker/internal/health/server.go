package health

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"sync/atomic"
	"time"
)

// Checker abstracts dependency health probes (Postgres, Redis).
type Checker interface {
	Ping(ctx context.Context) error
}

// CheckerFunc adapts a function to Checker.
type CheckerFunc func(ctx context.Context) error

// Ping invokes f(ctx).
func (f CheckerFunc) Ping(ctx context.Context) error { return f(ctx) }

// Metrics holds atomic Prometheus counters exposed by the worker on /metrics.
type Metrics struct {
	VerifiedValid        atomic.Int64
	VerifiedCatchAll     atomic.Int64
	VerifiedRisky        atomic.Int64
	VerifiedInvalid      atomic.Int64
	VerifiedUnknown      atomic.Int64
	SentOK               atomic.Int64
	SentSuppressed       atomic.Int64
	SentSkippedRateLimit atomic.Int64
	SentFailed           atomic.Int64
	SendJitterApplied    atomic.Int64
	GreylistRetries      atomic.Int64
	Bounces              atomic.Int64
	WarmupSends          atomic.Int64
	WarmupRescues        atomic.Int64
	InboundReplies       atomic.Int64
	InboundBounces       atomic.Int64
	InboundOOF           atomic.Int64
	InboundUnsubscribes  atomic.Int64
	InboundWarmupReplies atomic.Int64
}

// RecordVerification increments the counter matching a terminal verification status.
func (m *Metrics) RecordVerification(status string) {
	switch status {
	case "valid":
		m.VerifiedValid.Add(1)
	case "catch_all":
		m.VerifiedCatchAll.Add(1)
	case "risky":
		m.VerifiedRisky.Add(1)
	case "invalid":
		m.VerifiedInvalid.Add(1)
	default:
		m.VerifiedUnknown.Add(1)
	}
}

// RecordSend increments outbound send counters by outcome.
func (m *Metrics) RecordSend(status string) {
	switch status {
	case "sent":
		m.SentOK.Add(1)
	case "suppressed":
		m.SentSuppressed.Add(1)
	case "skipped_ratelimit":
		m.SentSkippedRateLimit.Add(1)
	default:
		m.SentFailed.Add(1)
	}
}

// RecordInboundEvent increments inbound classification counters and bounce totals.
func (m *Metrics) RecordInboundEvent(eventType string) {
	switch eventType {
	case "reply":
		m.InboundReplies.Add(1)
	case "bounce":
		m.InboundBounces.Add(1)
		m.Bounces.Add(1)
	case "oof":
		m.InboundOOF.Add(1)
	case "unsubscribe":
		m.InboundUnsubscribes.Add(1)
	case "warmup_reply":
		m.InboundWarmupReplies.Add(1)
	}
}

// Server serves /healthz and /metrics over HTTP.
type Server struct {
	postgres Checker
	redis    Checker
	metrics  *Metrics
	mux      *http.ServeMux
}

// NewServer creates an HTTP handler exposing /healthz and /metrics.
func NewServer(pg, rdb Checker, metrics *Metrics) *Server {
	if metrics == nil {
		metrics = &Metrics{}
	}
	s := &Server{
		postgres: pg,
		redis:    rdb,
		metrics:  metrics,
		mux:      http.NewServeMux(),
	}
	s.mux.HandleFunc("GET /healthz", s.handleHealthz)
	s.mux.HandleFunc("GET /metrics", s.handleMetrics)
	return s
}

// Handler returns the underlying HTTP handler.
func (s *Server) Handler() http.Handler {
	return s.mux
}

func (s *Server) handleHealthz(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()

	pgStatus := "ok"
	redisStatus := "ok"
	healthy := true

	if s.postgres == nil {
		pgStatus = "unconfigured"
		healthy = false
	} else if err := s.postgres.Ping(ctx); err != nil {
		pgStatus = "error: " + err.Error()
		healthy = false
	}

	if s.redis == nil {
		redisStatus = "unconfigured"
		healthy = false
	} else if err := s.redis.Ping(ctx); err != nil {
		redisStatus = "error: " + err.Error()
		healthy = false
	}

	statusStr := "ok"
	code := http.StatusOK
	if !healthy {
		statusStr = "degraded"
		code = http.StatusServiceUnavailable
	}

	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(map[string]string{
		"status":   statusStr,
		"postgres": pgStatus,
		"redis":    redisStatus,
	})
}

func (s *Server) handleMetrics(w http.ResponseWriter, _ *http.Request) {
	m := s.metrics
	totalVerified := m.VerifiedValid.Load() + m.VerifiedCatchAll.Load() + m.VerifiedRisky.Load() + m.VerifiedInvalid.Load() + m.VerifiedUnknown.Load()

	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	w.WriteHeader(http.StatusOK)

	fmt.Fprintln(w, "# HELP openlistkit_worker_verified_emails_total Total emails processed by the verification engine.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_verified_emails_total counter")
	fmt.Fprintf(w, "openlistkit_worker_verified_emails_total{status=\"valid\"} %d\n", m.VerifiedValid.Load())
	fmt.Fprintf(w, "openlistkit_worker_verified_emails_total{status=\"catch_all\"} %d\n", m.VerifiedCatchAll.Load())
	fmt.Fprintf(w, "openlistkit_worker_verified_emails_total{status=\"risky\"} %d\n", m.VerifiedRisky.Load())
	fmt.Fprintf(w, "openlistkit_worker_verified_emails_total{status=\"invalid\"} %d\n", m.VerifiedInvalid.Load())
	fmt.Fprintf(w, "openlistkit_worker_verified_emails_total{status=\"unknown\"} %d\n", m.VerifiedUnknown.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_verified_total Total terminal email verifications.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_verified_total counter")
	fmt.Fprintf(w, "openlistkit_worker_verified_total %d\n", totalVerified)

	fmt.Fprintln(w, "# HELP openlistkit_worker_sent_emails_total Total outbound send jobs processed by outcome.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_sent_emails_total counter")
	fmt.Fprintf(w, "openlistkit_worker_sent_emails_total{status=\"sent\"} %d\n", m.SentOK.Load())
	fmt.Fprintf(w, "openlistkit_worker_sent_emails_total{status=\"suppressed\"} %d\n", m.SentSuppressed.Load())
	fmt.Fprintf(w, "openlistkit_worker_sent_emails_total{status=\"skipped_ratelimit\"} %d\n", m.SentSkippedRateLimit.Load())
	fmt.Fprintf(w, "openlistkit_worker_sent_emails_total{status=\"failed\"} %d\n", m.SentFailed.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_send_jitter_applied_total Total outbound sends delayed by randomized SMTP send jitter.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_send_jitter_applied_total counter")
	fmt.Fprintf(w, "openlistkit_worker_send_jitter_applied_total %d\n", m.SendJitterApplied.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_greylist_retries_total Total greylist deferrals scheduled for retry.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_greylist_retries_total counter")
	fmt.Fprintf(w, "openlistkit_worker_greylist_retries_total %d\n", m.GreylistRetries.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_bounces_total Total inbound bounce events parsed.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_bounces_total counter")
	fmt.Fprintf(w, "openlistkit_worker_bounces_total %d\n", m.Bounces.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_warmup_sends_total Total warmup emails sent.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_warmup_sends_total counter")
	fmt.Fprintf(w, "openlistkit_worker_warmup_sends_total %d\n", m.WarmupSends.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_warmup_rescues_total Total warmup threads rescued from spam folders.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_warmup_rescues_total counter")
	fmt.Fprintf(w, "openlistkit_worker_warmup_rescues_total %d\n", m.WarmupRescues.Load())

	fmt.Fprintln(w, "# HELP openlistkit_worker_inbound_events_total Total inbound events published by event type.")
	fmt.Fprintln(w, "# TYPE openlistkit_worker_inbound_events_total counter")
	fmt.Fprintf(w, "openlistkit_worker_inbound_events_total{event_type=\"reply\"} %d\n", m.InboundReplies.Load())
	fmt.Fprintf(w, "openlistkit_worker_inbound_events_total{event_type=\"bounce\"} %d\n", m.InboundBounces.Load())
	fmt.Fprintf(w, "openlistkit_worker_inbound_events_total{event_type=\"oof\"} %d\n", m.InboundOOF.Load())
	fmt.Fprintf(w, "openlistkit_worker_inbound_events_total{event_type=\"unsubscribe\"} %d\n", m.InboundUnsubscribes.Load())
	fmt.Fprintf(w, "openlistkit_worker_inbound_events_total{event_type=\"warmup_reply\"} %d\n", m.InboundWarmupReplies.Load())
}
