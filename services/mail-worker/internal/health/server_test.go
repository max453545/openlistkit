package health

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestHealthzAndMetrics(t *testing.T) {
	ok := CheckerFunc(func(context.Context) error { return nil })
	fail := CheckerFunc(func(context.Context) error { return errors.New("connection refused") })

	metrics := &Metrics{}
	metrics.RecordVerification("valid")
	metrics.RecordVerification("invalid")
	metrics.RecordSend("sent")
	metrics.RecordSend("suppressed")
	metrics.SendJitterApplied.Add(4)
	metrics.GreylistRetries.Add(3)
	metrics.RecordInboundEvent("bounce")
	metrics.WarmupSends.Add(2)
	metrics.WarmupRescues.Add(1)

	srv := NewServer(ok, ok, metrics)

	req := httptest.NewRequest(http.MethodGet, "/healthz", nil)
	rec := httptest.NewRecorder()
	srv.Handler().ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("expected 200 OK, got %d", rec.Code)
	}
	var body map[string]string
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode healthz json: %v", err)
	}
	if body["status"] != "ok" || body["postgres"] != "ok" || body["redis"] != "ok" {
		t.Fatalf("unexpected healthz body: %+v", body)
	}

	degraded := NewServer(ok, fail, metrics)
	rec2 := httptest.NewRecorder()
	degraded.Handler().ServeHTTP(rec2, req)
	if rec2.Code != http.StatusServiceUnavailable {
		t.Fatalf("expected 503 when redis down, got %d", rec2.Code)
	}

	mreq := httptest.NewRequest(http.MethodGet, "/metrics", nil)
	mrec := httptest.NewRecorder()
	srv.Handler().ServeHTTP(mrec, mreq)
	if mrec.Code != http.StatusOK {
		t.Fatalf("expected 200 on /metrics, got %d", mrec.Code)
	}
	out := mrec.Body.String()
	for _, want := range []string{
		`openlistkit_worker_verified_emails_total{status="valid"} 1`,
		`openlistkit_worker_verified_emails_total{status="invalid"} 1`,
		`openlistkit_worker_sent_emails_total{status="sent"} 1`,
		`openlistkit_worker_sent_emails_total{status="suppressed"} 1`,
		`# TYPE openlistkit_worker_send_jitter_applied_total counter`,
		`openlistkit_worker_send_jitter_applied_total 4`,
		`openlistkit_worker_greylist_retries_total 3`,
		`openlistkit_worker_bounces_total 1`,
		`openlistkit_worker_warmup_sends_total 2`,
		`openlistkit_worker_warmup_rescues_total 1`,
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("metrics missing %q in:\n%s", want, out)
		}
	}
}
