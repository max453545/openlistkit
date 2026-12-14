package store

import (
	"context"
	"testing"
	"time"

	"github.com/google/uuid"
)

func TestPostgresAndRedisStoreIntegration(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	pg, err := NewPostgresStore(ctx, "postgresql://openlistkit:openlistkit@localhost:5432/openlistkit")
	if err != nil {
		t.Skip("postgres init failed:", err)
	}
	defer pg.Close()
	if err := pg.Ping(ctx); err != nil {
		t.Skip("postgres unreachable:", err)
	}

	rdb, err := NewRedisStore("redis://localhost:6379/14")
	if err != nil {
		t.Skip("redis init failed:", err)
	}
	defer func() { _ = rdb.Close() }()
	if err := rdb.Ping(ctx); err != nil {
		t.Skip("redis unreachable:", err)
	}

	wsID := uuid.NewString()
	slug := "go-test-" + wsID[:8]
	_, err = pg.Pool().Exec(ctx, `INSERT INTO workspaces (id, name, slug) VALUES ($1::uuid, 'Go Test WS', $2)`, wsID, slug)
	if err != nil {
		t.Fatalf("insert test workspace: %v", err)
	}
	t.Cleanup(func() {
		cleanCtx, cancelClean := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancelClean()
		_, _ = pg.Pool().Exec(cleanCtx, `DELETE FROM workspaces WHERE id = $1::uuid`, wsID)
	})

	contactID := uuid.NewString()
	jobID := uuid.NewString()
	mbID := uuid.NewString()
	peerID := uuid.NewString()
	sendJobID := uuid.NewString()

	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO contacts (id, workspace_id, email, first_name)
		VALUES ($1::uuid, $2::uuid, 'alice@acme.test', 'Alice')`, contactID, wsID)
	if err != nil {
		t.Fatalf("insert contact: %v", err)
	}
	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO enrichment_jobs (id, workspace_id, job_type, status, total_items)
		VALUES ($1::uuid, $2::uuid, 'verify_single', 'queued', 1)`, jobID, wsID)
	if err != nil {
		t.Fatalf("insert enrichment_job: %v", err)
	}

	if err := pg.MarkJobRunning(ctx, wsID, jobID); err != nil {
		t.Fatalf("MarkJobRunning: %v", err)
	}

	if err := pg.SaveVerificationOutcome(ctx, VerificationRecord{
		WorkspaceID: wsID,
		ContactID:   contactID,
		JobID:       jobID,
		Email:       "alice@acme.test",
		Domain:      "acme.test",
		Status:      "valid",
		SubStatus:   "smtp_250",
		Score:       95,
		MXRecords:   []string{"mx1.acme.test"},
		MXProvider:  "custom_smtp",
		SMTPCode:    250,
		SMTPBanner:  "220 mx1.acme.test",
		CheckedAt:   time.Now().UTC(),
	}); err != nil {
		t.Fatalf("SaveVerificationOutcome: %v", err)
	}

	var contactStatus, jobStatus string
	var jobProc, jobValid int
	if err := pg.Pool().QueryRow(ctx, `SELECT verification_status FROM contacts WHERE id = $1::uuid`, contactID).Scan(&contactStatus); err != nil || contactStatus != "valid" {
		t.Fatalf("expected contact status valid, got %q err=%v", contactStatus, err)
	}
	if err := pg.Pool().QueryRow(ctx, `SELECT status, processed_items, valid_items FROM enrichment_jobs WHERE id = $1::uuid`, jobID).Scan(&jobStatus, &jobProc, &jobValid); err != nil || jobStatus != "completed" || jobProc != 1 || jobValid != 1 {
		t.Fatalf("unexpected enrichment_job state: status=%q proc=%d valid=%d err=%v", jobStatus, jobProc, jobValid, err)
	}

	// Mailboxes, suppression, send_jobs, email_threads/email_messages, and warmup_logs
	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO mailboxes (id, workspace_id, email, display_name, provider, smtp_host, smtp_port, smtp_use_tls, encrypted_credentials, daily_limit, warmup_enabled)
		VALUES
			($1::uuid, $3::uuid, 'mb1@acme.test', 'MB1', 'mailpit', 'localhost', 1025, false, 'v1:placeholder', 50, true),
			($2::uuid, $3::uuid, 'mb2@acme.test', 'MB2', 'mailpit', 'localhost', 1025, false, 'v1:placeholder', 50, true)`,
		mbID, peerID, wsID)
	if err != nil {
		t.Fatalf("insert mailboxes: %v", err)
	}
	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO warmup_configs (workspace_id, mailbox_id, enabled)
		VALUES ($1::uuid, $2::uuid, true), ($1::uuid, $3::uuid, true)`, wsID, mbID, peerID)
	if err != nil {
		t.Fatalf("insert warmup_configs: %v", err)
	}

	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO suppression_entries (workspace_id, email, domain, reason)
		VALUES ($1::uuid, 'suppressed@acme.test', 'acme.test', 'unsubscribe')`, wsID)
	if err != nil {
		t.Fatalf("insert suppression: %v", err)
	}
	sup, err := pg.IsSuppressed(ctx, wsID, "SUPPRESSED@acme.test")
	if err != nil || !sup {
		t.Fatalf("expected suppressed=true, got %v err=%v", sup, err)
	}

	_, err = pg.Pool().Exec(ctx, `
		INSERT INTO send_jobs (id, workspace_id, mailbox_id, contact_id, to_email, subject, body_text, rfc_message_id, is_warmup, status)
		VALUES ($1::uuid, $2::uuid, $3::uuid, $4::uuid, 'alice@acme.test', 'Hi', 'Body', '<sj-1@acme.test>', false, 'queued')`,
		sendJobID, wsID, mbID, contactID)
	if err != nil {
		t.Fatalf("insert send_job: %v", err)
	}

	if err := pg.RecordSendSuccess(ctx, SendSuccessParams{
		SendJobID:    sendJobID,
		WorkspaceID:  wsID,
		MailboxID:    mbID,
		ContactID:    contactID,
		FromEmail:    "mb1@acme.test",
		ToEmail:      "alice@acme.test",
		Subject:      "Hi",
		BodyText:     "Body",
		RFCMessageID: "<sj-1@acme.test>",
		IsWarmup:     false,
	}); err != nil {
		t.Fatalf("RecordSendSuccess: %v", err)
	}

	var msgCount int
	if err := pg.Pool().QueryRow(ctx, `SELECT COUNT(*) FROM email_messages WHERE workspace_id = $1::uuid AND rfc_message_id = '<sj-1@acme.test>'`, wsID).Scan(&msgCount); err != nil || msgCount != 1 {
		t.Fatalf("expected 1 email_messages row, got %d err=%v", msgCount, err)
	}

	wuList, err := pg.ListWarmupEnabledMailboxes(ctx)
	if err != nil || len(wuList) < 2 {
		t.Fatalf("expected >= 2 warmup mailboxes, got %d err=%v", len(wuList), err)
	}

	// Redis CatchAll cache & RateLimit atomic INCR+EXPIRE
	now := time.Now().UTC()
	rlKey := RateLimitKey(mbID, now)
	_ = rdb.Client().Del(ctx, rlKey, CacheCatchAllPrefix+"acme.test").Err()
	defer func() {
		_ = rdb.Client().Del(ctx, rlKey, CacheCatchAllPrefix+"acme.test").Err()
	}()

	n, err := rdb.IncrMailboxDailySent(ctx, mbID, now)
	if err != nil || n != 1 {
		t.Fatalf("IncrMailboxDailySent = %d err=%v", n, err)
	}
	ttl, err := rdb.Client().TTL(ctx, rlKey).Result()
	if err != nil || ttl <= 0 {
		t.Fatalf("expected positive TTL on ratelimit:inbox key, got %v err=%v", ttl, err)
	}

	if err := rdb.SetCatchAllCache(ctx, "ACME.TEST", CatchAllCacheEntry{IsCatchAll: true, MXProvider: "google_workspace"}); err != nil {
		t.Fatalf("SetCatchAllCache: %v", err)
	}
	cached, err := rdb.GetCatchAllCache(ctx, "acme.test")
	if err != nil || cached == nil || !cached.IsCatchAll || cached.MXProvider != "google_workspace" {
		t.Fatalf("unexpected GetCatchAllCache: %+v err=%v", cached, err)
	}
}
