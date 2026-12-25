package store

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

// PostgresStore encapsulates all PostgreSQL queries used by mail-worker.
type PostgresStore struct {
	pool *pgxpool.Pool
}

// NewPostgresStore connects a pgxpool.Pool and verifies initial connectivity.
func NewPostgresStore(ctx context.Context, databaseURL string) (*PostgresStore, error) {
	cfg, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return nil, fmt.Errorf("parse database url: %w", err)
	}
	cfg.MaxConns = 16
	cfg.MinConns = 2
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, fmt.Errorf("create pgx pool: %w", err)
	}
	return &PostgresStore{pool: pool}, nil
}

// Ping checks Postgres liveness for /healthz.
func (s *PostgresStore) Ping(ctx context.Context) error {
	return s.pool.Ping(ctx)
}

// Close closes the underlying connection pool.
func (s *PostgresStore) Close() {
	if s.pool != nil {
		s.pool.Close()
	}
}

// Pool exposes the underlying pgxpool.Pool for advanced/integration checks.
func (s *PostgresStore) Pool() *pgxpool.Pool {
	return s.pool
}

// VerificationRecord holds the persistence payload for a terminal email verification.
type VerificationRecord struct {
	WorkspaceID        string
	ContactID          string
	JobID              string
	Email              string
	Domain             string
	Status             string
	SubStatus          string
	Score              int
	MXRecords          []string
	MXProvider         string
	IsCatchAll         bool
	IsDisposable       bool
	IsRoleBased        bool
	SMTPCode           int
	SMTPBanner         string
	ExternalPluginUsed bool
	CheckedAt          time.Time
}

// Mailbox mirrors a row from the mailboxes table.
type Mailbox struct {
	ID                   string
	WorkspaceID          string
	Email                string
	DisplayName          string
	Provider             string
	SMTPHost             string
	SMTPPort             int
	SMTPUseTLS           bool
	IMAPHost             string
	IMAPPort             int
	IMAPUseTLS           bool
	EncryptedCredentials string
	DailyLimit           int
	WarmupEnabled        bool
	Status               string
	HealthScore          int
	TenantKey            string
	TenantDailyLimit     int
	CreatedAt            time.Time
}

// WarmupConfig mirrors a row from warmup_configs.
type WarmupConfig struct {
	ID               string
	WorkspaceID      string
	MailboxID        string
	Enabled          bool
	DailyTarget      int
	RampIncrement    int
	CurrentDailyCap  int
	ReplyRatePercent int
	WarmupTag        string
}

// WarmupMailbox pairs a Mailbox with its WarmupConfig.
type WarmupMailbox struct {
	Mailbox Mailbox
	Config  WarmupConfig
}

// SendJobRow holds relevant metadata from send_jobs.
type SendJobRow struct {
	ID               string
	WorkspaceID      string
	CampaignID       string
	EnrollmentID     string
	MailboxID        string
	ContactID        string
	ToEmail          string
	Subject          string
	BodyText         string
	RFCMessageID     string
	InReplyTo        string
	ReferencesHeader string
	IsWarmup         bool
	Status           string
	Attempt          int
}

// SendSuccessParams captures state to record after an outbound email succeeds.
type SendSuccessParams struct {
	SendJobID        string
	WorkspaceID      string
	CampaignID       string
	MailboxID        string
	ContactID        string
	FromEmail        string
	ToEmail          string
	Subject          string
	BodyText         string
	RFCMessageID     string
	InReplyTo        string
	ReferencesHeader string
	IsWarmup         bool
}

// WarmupEnqueueParams captures fields for inserting a warmup send_jobs + warmup_logs row.
type WarmupEnqueueParams struct {
	SendJobID    string
	WorkspaceID  string
	MailboxID    string
	PeerID       string
	ToEmail      string
	Subject      string
	BodyText     string
	RFCMessageID string
	InReplyTo    string
	References   string
	Direction    string // "sent" or "replied"
}

// SaveVerificationOutcome inserts verification_results, updates contacts, and increments enrichment_jobs atomically.
func (s *PostgresStore) SaveVerificationOutcome(ctx context.Context, rec VerificationRecord) error {
	wsUUID, err := uuid.Parse(strings.TrimSpace(rec.WorkspaceID))
	if err != nil {
		return fmt.Errorf("invalid workspace_id %q: %w", rec.WorkspaceID, err)
	}

	var contactUUID *uuid.UUID
	if trimmed := strings.TrimSpace(rec.ContactID); trimmed != "" {
		if parsed, err := uuid.Parse(trimmed); err == nil {
			contactUUID = &parsed
		}
	}

	var jobUUID *uuid.UUID
	if trimmed := strings.TrimSpace(rec.JobID); trimmed != "" {
		if parsed, err := uuid.Parse(trimmed); err == nil {
			jobUUID = &parsed
		}
	}

	if rec.MXRecords == nil {
		rec.MXRecords = []string{}
	}
	mxJSON, err := json.Marshal(rec.MXRecords)
	if err != nil {
		return fmt.Errorf("marshal mx_records: %w", err)
	}

	var smtpCode *int
	if rec.SMTPCode > 0 {
		code := rec.SMTPCode
		smtpCode = &code
	}
	var smtpBanner *string
	if rec.SMTPBanner != "" {
		b := rec.SMTPBanner
		smtpBanner = &b
	}
	var subStatus *string
	if rec.SubStatus != "" {
		ss := rec.SubStatus
		subStatus = &ss
	}
	var mxProvider *string
	if rec.MXProvider != "" {
		mp := rec.MXProvider
		mxProvider = &mp
	}
	checkedAt := rec.CheckedAt
	if checkedAt.IsZero() {
		checkedAt = time.Now().UTC()
	}

	tx, err := s.pool.BeginTx(ctx, pgx.TxOptions{})
	if err != nil {
		return fmt.Errorf("begin tx: %w", err)
	}
	defer func() { _ = tx.Rollback(ctx) }()

	_, err = tx.Exec(ctx, `
		INSERT INTO verification_results (
			workspace_id, contact_id, job_id, email, domain, status, sub_status,
			score, mx_records, mx_provider, is_catch_all, is_disposable, is_role_based,
			smtp_code, smtp_banner, external_plugin_used, checked_at
		) VALUES (
			$1, $2, $3, $4, $5, $6, $7,
			$8, $9::jsonb, $10, $11, $12, $13,
			$14, $15, $16, $17
		)`,
		wsUUID, contactUUID, jobUUID, strings.ToLower(rec.Email), strings.ToLower(rec.Domain),
		rec.Status, subStatus, rec.Score, string(mxJSON), mxProvider,
		rec.IsCatchAll, rec.IsDisposable, rec.IsRoleBased,
		smtpCode, smtpBanner, rec.ExternalPluginUsed, checkedAt,
	)
	if err != nil {
		return fmt.Errorf("insert verification_results: %w", err)
	}

	if contactUUID != nil {
		_, err = tx.Exec(ctx, `
			UPDATE contacts
			SET verification_status = $1,
			    verification_score = $2,
			    verified_at = $3,
			    updated_at = now()
			WHERE id = $4 AND workspace_id = $5`,
			rec.Status, rec.Score, checkedAt, *contactUUID, wsUUID,
		)
		if err != nil {
			return fmt.Errorf("update contacts: %w", err)
		}
	}

	if jobUUID != nil {
		validDelta := 0
		failedDelta := 0
		switch rec.Status {
		case "valid":
			validDelta = 1
		case "invalid":
			failedDelta = 1
		}
		_, err = tx.Exec(ctx, `
			UPDATE enrichment_jobs
			SET processed_items = processed_items + 1,
			    valid_items = valid_items + $1,
			    failed_items = failed_items + $2,
			    status = CASE
			        WHEN total_items > 0 AND processed_items + 1 >= total_items THEN 'completed'
			        WHEN status = 'queued' THEN 'running'
			        ELSE status
			    END,
			    completed_at = CASE
			        WHEN total_items > 0 AND processed_items + 1 >= total_items THEN now()
			        ELSE completed_at
			    END
			WHERE id = $3 AND workspace_id = $4`,
			validDelta, failedDelta, *jobUUID, wsUUID,
		)
		if err != nil {
			return fmt.Errorf("update enrichment_jobs: %w", err)
		}
	}

	if err := tx.Commit(ctx); err != nil {
		return fmt.Errorf("commit verification outcome: %w", err)
	}
	return nil
}

// MarkJobRunning transitions a queued enrichment job to running while waiting on greylist retries.
func (s *PostgresStore) MarkJobRunning(ctx context.Context, workspaceID, jobID string) error {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return nil
	}
	jobUUID, err := uuid.Parse(strings.TrimSpace(jobID))
	if err != nil {
		return nil
	}
	_, err = s.pool.Exec(ctx, `
		UPDATE enrichment_jobs
		SET status = 'running'
		WHERE id = $1 AND workspace_id = $2 AND status = 'queued'`,
		jobUUID, wsUUID,
	)
	return err
}

// IsSuppressed checks whether lower(email) is present in suppression_entries for workspaceID.
func (s *PostgresStore) IsSuppressed(ctx context.Context, workspaceID, email string) (bool, error) {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return false, fmt.Errorf("invalid workspace_id: %w", err)
	}
	var exists bool
	err = s.pool.QueryRow(ctx, `
		SELECT EXISTS(
			SELECT 1 FROM suppression_entries
			WHERE workspace_id = $1 AND lower(email) = lower($2)
		)`,
		wsUUID, strings.TrimSpace(email),
	).Scan(&exists)
	return exists, err
}

// GetMailbox fetches a mailbox strictly scoped to workspaceID.
func (s *PostgresStore) GetMailbox(ctx context.Context, workspaceID, mailboxID string) (*Mailbox, error) {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return nil, fmt.Errorf("invalid workspace_id: %w", err)
	}
	mbUUID, err := uuid.Parse(strings.TrimSpace(mailboxID))
	if err != nil {
		return nil, fmt.Errorf("invalid mailbox_id: %w", err)
	}

	var m Mailbox
	var imapHost *string
	var imapPort *int
	err = s.pool.QueryRow(ctx, `
		SELECT id::text, workspace_id::text, email, display_name, provider,
		       smtp_host, smtp_port, smtp_use_tls,
		       imap_host, imap_port, imap_use_tls,
		       encrypted_credentials, daily_limit, warmup_enabled, status, health_score,
		       COALESCE(tenant_key, ''), COALESCE(tenant_daily_limit, 0), created_at
		FROM mailboxes
		WHERE id = $1 AND workspace_id = $2`,
		mbUUID, wsUUID,
	).Scan(
		&m.ID, &m.WorkspaceID, &m.Email, &m.DisplayName, &m.Provider,
		&m.SMTPHost, &m.SMTPPort, &m.SMTPUseTLS,
		&imapHost, &imapPort, &m.IMAPUseTLS,
		&m.EncryptedCredentials, &m.DailyLimit, &m.WarmupEnabled, &m.Status, &m.HealthScore,
		&m.TenantKey, &m.TenantDailyLimit, &m.CreatedAt,
	)
	if err != nil {
		return nil, err
	}
	if imapHost != nil {
		m.IMAPHost = *imapHost
	}
	if imapPort != nil {
		m.IMAPPort = *imapPort
	}
	return &m, nil
}

// GetSendJob loads a send_jobs row scoped to workspaceID. Returns nil, nil if not found.
func (s *PostgresStore) GetSendJob(ctx context.Context, workspaceID, sendJobID string) (*SendJobRow, error) {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return nil, fmt.Errorf("invalid workspace_id: %w", err)
	}
	sjUUID, err := uuid.Parse(strings.TrimSpace(sendJobID))
	if err != nil {
		return nil, fmt.Errorf("invalid send_job_id: %w", err)
	}

	var row SendJobRow
	var campID, enrID, contactID, inReplyTo, refs *string
	err = s.pool.QueryRow(ctx, `
		SELECT id::text, workspace_id::text, campaign_id::text, enrollment_id::text,
		       mailbox_id::text, contact_id::text, to_email, subject, body_text,
		       rfc_message_id, in_reply_to, references_header, is_warmup, status, attempt
		FROM send_jobs
		WHERE id = $1 AND workspace_id = $2`,
		sjUUID, wsUUID,
	).Scan(
		&row.ID, &row.WorkspaceID, &campID, &enrID,
		&row.MailboxID, &contactID, &row.ToEmail, &row.Subject, &row.BodyText,
		&row.RFCMessageID, &inReplyTo, &refs, &row.IsWarmup, &row.Status, &row.Attempt,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if campID != nil {
		row.CampaignID = *campID
	}
	if enrID != nil {
		row.EnrollmentID = *enrID
	}
	if contactID != nil {
		row.ContactID = *contactID
	}
	if inReplyTo != nil {
		row.InReplyTo = *inReplyTo
	}
	if refs != nil {
		row.ReferencesHeader = *refs
	}
	return &row, nil
}

// GetWarmupConfig fetches warmup_configs for a mailbox if present.
func (s *PostgresStore) GetWarmupConfig(ctx context.Context, workspaceID, mailboxID string) (*WarmupConfig, error) {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return nil, fmt.Errorf("invalid workspace_id: %w", err)
	}
	mbUUID, err := uuid.Parse(strings.TrimSpace(mailboxID))
	if err != nil {
		return nil, fmt.Errorf("invalid mailbox_id: %w", err)
	}

	var wc WarmupConfig
	err = s.pool.QueryRow(ctx, `
		SELECT id::text, workspace_id::text, mailbox_id::text, enabled,
		       daily_target, ramp_increment, current_daily_cap, reply_rate_percent, warmup_tag
		FROM warmup_configs
		WHERE mailbox_id = $1 AND workspace_id = $2`,
		mbUUID, wsUUID,
	).Scan(
		&wc.ID, &wc.WorkspaceID, &wc.MailboxID, &wc.Enabled,
		&wc.DailyTarget, &wc.RampIncrement, &wc.CurrentDailyCap, &wc.ReplyRatePercent, &wc.WarmupTag,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &wc, nil
}

// MarkSendJobStatus updates send_jobs.status (e.g. suppressed, skipped_ratelimit, failed).
func (s *PostgresStore) MarkSendJobStatus(ctx context.Context, workspaceID, sendJobID, status, errMsg string, incAttempt bool) error {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return fmt.Errorf("invalid workspace_id: %w", err)
	}
	sjUUID, err := uuid.Parse(strings.TrimSpace(sendJobID))
	if err != nil {
		return fmt.Errorf("invalid send_job_id: %w", err)
	}
	var errPtr *string
	if errMsg != "" {
		errPtr = &errMsg
	}
	attemptDelta := 0
	if incAttempt {
		attemptDelta = 1
	}
	_, err = s.pool.Exec(ctx, `
		UPDATE send_jobs
		SET status = $1,
		    error_message = $2,
		    attempt = attempt + $3
		WHERE id = $4 AND workspace_id = $5`,
		status, errPtr, attemptDelta, sjUUID, wsUUID,
	)
	return err
}

// RecordSendSuccess atomically updates send_jobs and inserts email_messages or updates warmup_logs.
func (s *PostgresStore) RecordSendSuccess(ctx context.Context, p SendSuccessParams) error {
	wsUUID, err := uuid.Parse(strings.TrimSpace(p.WorkspaceID))
	if err != nil {
		return fmt.Errorf("invalid workspace_id: %w", err)
	}
	sjUUID, err := uuid.Parse(strings.TrimSpace(p.SendJobID))
	if err != nil {
		return fmt.Errorf("invalid send_job_id: %w", err)
	}
	mbUUID, err := uuid.Parse(strings.TrimSpace(p.MailboxID))
	if err != nil {
		return fmt.Errorf("invalid mailbox_id: %w", err)
	}
	var campUUID *uuid.UUID
	if c, err := uuid.Parse(strings.TrimSpace(p.CampaignID)); err == nil {
		campUUID = &c
	}
	var contactUUID *uuid.UUID
	if c, err := uuid.Parse(strings.TrimSpace(p.ContactID)); err == nil {
		contactUUID = &c
	}

	tx, err := s.pool.BeginTx(ctx, pgx.TxOptions{})
	if err != nil {
		return fmt.Errorf("begin tx: %w", err)
	}
	defer func() { _ = tx.Rollback(ctx) }()

	_, err = tx.Exec(ctx, `
		UPDATE send_jobs
		SET status = 'sent',
		    sent_at = now(),
		    rfc_message_id = $3,
		    error_message = NULL,
		    attempt = attempt + 1
		WHERE id = $1 AND workspace_id = $2`,
		sjUUID, wsUUID, p.RFCMessageID,
	)
	if err != nil {
		return fmt.Errorf("update send_jobs sent: %w", err)
	}

	if p.IsWarmup {
		tag, err := tx.Exec(ctx, `
			UPDATE warmup_logs
			SET status = CASE WHEN direction = 'replied' THEN 'replied' ELSE 'sent' END
			WHERE workspace_id = $1 AND rfc_message_id = $2 AND status = 'queued'`,
			wsUUID, p.RFCMessageID,
		)
		if err != nil {
			return fmt.Errorf("update warmup_logs: %w", err)
		}
		if tag.RowsAffected() == 0 {
			_, err = tx.Exec(ctx, `
				INSERT INTO warmup_logs (workspace_id, mailbox_id, direction, rfc_message_id, status, details)
				VALUES ($1, $2, 'sent', $3, 'sent', '{}'::jsonb)`,
				wsUUID, mbUUID, p.RFCMessageID,
			)
			if err != nil {
				return fmt.Errorf("insert warmup_logs: %w", err)
			}
		}
		return tx.Commit(ctx)
	}

	// Non-warmup send: ensure an outbound email_messages record exists without duplicating
	// messages already pre-created by api-core (e.g. /inbox/threads/{id}/reply).
	var msgExists bool
	if p.RFCMessageID != "" {
		err = tx.QueryRow(ctx, `
			SELECT EXISTS(
				SELECT 1 FROM email_messages
				WHERE workspace_id = $1 AND rfc_message_id = $2
			)`,
			wsUUID, p.RFCMessageID,
		).Scan(&msgExists)
		if err != nil {
			return fmt.Errorf("check existing email_messages: %w", err)
		}
	}

	if !msgExists {
		var threadID uuid.UUID
		var foundThread bool

		if strings.TrimSpace(p.InReplyTo) != "" {
			err = tx.QueryRow(ctx, `
				SELECT thread_id FROM email_messages
				WHERE workspace_id = $1 AND rfc_message_id = $2
				LIMIT 1`,
				wsUUID, strings.TrimSpace(p.InReplyTo),
			).Scan(&threadID)
			if err == nil {
				foundThread = true
			} else if !errors.Is(err, pgx.ErrNoRows) {
				return fmt.Errorf("lookup thread by in_reply_to: %w", err)
			}
		}

		if !foundThread && campUUID != nil && contactUUID != nil {
			err = tx.QueryRow(ctx, `
				SELECT id FROM email_threads
				WHERE workspace_id = $1 AND campaign_id = $2 AND contact_id = $3
				ORDER BY created_at DESC
				LIMIT 1`,
				wsUUID, *campUUID, *contactUUID,
			).Scan(&threadID)
			if err == nil {
				foundThread = true
			} else if !errors.Is(err, pgx.ErrNoRows) {
				return fmt.Errorf("lookup thread by campaign/contact: %w", err)
			}
		}

		if !foundThread {
			err = tx.QueryRow(ctx, `
				INSERT INTO email_threads (
					workspace_id, mailbox_id, contact_id, campaign_id,
					subject, status, sentiment, is_unread, last_message_at
				) VALUES ($1, $2, $3, $4, $5, 'open', 'neutral', false, now())
				RETURNING id`,
				wsUUID, mbUUID, contactUUID, campUUID, p.Subject,
			).Scan(&threadID)
			if err != nil {
				return fmt.Errorf("insert email_threads: %w", err)
			}
		} else {
			_, err = tx.Exec(ctx, `
				UPDATE email_threads SET last_message_at = now(), updated_at = now()
				WHERE id = $1`,
				threadID,
			)
			if err != nil {
				return fmt.Errorf("update email_threads: %w", err)
			}
		}

		var inReplyToPtr, refsPtr, rfcMsgPtr *string
		if v := strings.TrimSpace(p.InReplyTo); v != "" {
			inReplyToPtr = &v
		}
		if v := strings.TrimSpace(p.ReferencesHeader); v != "" {
			refsPtr = &v
		}
		if v := strings.TrimSpace(p.RFCMessageID); v != "" {
			rfcMsgPtr = &v
		}

		_, err = tx.Exec(ctx, `
			INSERT INTO email_messages (
				workspace_id, thread_id, mailbox_id, direction, from_email, to_email,
				subject, body_text, rfc_message_id, in_reply_to, references_header,
				event_type, sent_or_received_at
			) VALUES ($1, $2, $3, 'outbound', $4, $5, $6, $7, $8, $9, $10, 'message', now())`,
			wsUUID, threadID, mbUUID, p.FromEmail, p.ToEmail,
			p.Subject, p.BodyText, rfcMsgPtr, inReplyToPtr, refsPtr,
		)
		if err != nil {
			return fmt.Errorf("insert email_messages: %w", err)
		}
	}

	return tx.Commit(ctx)
}

// MarkWarmupLogFailed marks queued warmup_logs as failed on SMTP failure.
func (s *PostgresStore) MarkWarmupLogFailed(ctx context.Context, workspaceID, rfcMessageID, reason string) error {
	wsUUID, err := uuid.Parse(strings.TrimSpace(workspaceID))
	if err != nil {
		return nil
	}
	details, _ := json.Marshal(map[string]string{"error": reason})
	_, err = s.pool.Exec(ctx, `
		UPDATE warmup_logs
		SET status = 'failed', details = details || $3::jsonb
		WHERE workspace_id = $1 AND rfc_message_id = $2 AND status = 'queued'`,
		wsUUID, rfcMessageID, string(details),
	)
	return err
}

// ListActiveMailboxes returns all active mailboxes for IMAP/Mailpit polling.
func (s *PostgresStore) ListActiveMailboxes(ctx context.Context) ([]Mailbox, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT id::text, workspace_id::text, email, display_name, provider,
		       smtp_host, smtp_port, smtp_use_tls,
		       imap_host, imap_port, imap_use_tls,
		       encrypted_credentials, daily_limit, warmup_enabled, status, health_score, created_at
		FROM mailboxes
		WHERE status = 'active'
		ORDER BY created_at ASC`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var result []Mailbox
	for rows.Next() {
		var m Mailbox
		var imapHost *string
		var imapPort *int
		if err := rows.Scan(
			&m.ID, &m.WorkspaceID, &m.Email, &m.DisplayName, &m.Provider,
			&m.SMTPHost, &m.SMTPPort, &m.SMTPUseTLS,
			&imapHost, &imapPort, &m.IMAPUseTLS,
			&m.EncryptedCredentials, &m.DailyLimit, &m.WarmupEnabled, &m.Status, &m.HealthScore, &m.CreatedAt,
		); err != nil {
			return nil, err
		}
		if imapHost != nil {
			m.IMAPHost = *imapHost
		}
		if imapPort != nil {
			m.IMAPPort = *imapPort
		}
		result = append(result, m)
	}
	return result, rows.Err()
}

// UpdateMailboxSyncedAt updates last_synced_at and optional last_error on mailboxes.
func (s *PostgresStore) UpdateMailboxSyncedAt(ctx context.Context, mailboxID string, syncErr string) error {
	mbUUID, err := uuid.Parse(strings.TrimSpace(mailboxID))
	if err != nil {
		return err
	}
	var errPtr *string
	if syncErr != "" {
		errPtr = &syncErr
	}
	_, err = s.pool.Exec(ctx, `
		UPDATE mailboxes
		SET last_synced_at = now(),
		    last_error = $2,
		    updated_at = now()
		WHERE id = $1`,
		mbUUID, errPtr,
	)
	return err
}

// ListWarmupEnabledMailboxes returns active mailboxes with warmup enabled.
func (s *PostgresStore) ListWarmupEnabledMailboxes(ctx context.Context) ([]WarmupMailbox, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT m.id::text, m.workspace_id::text, m.email, m.display_name, m.provider,
		       m.smtp_host, m.smtp_port, m.smtp_use_tls,
		       m.imap_host, m.imap_port, m.imap_use_tls,
		       m.encrypted_credentials, m.daily_limit, m.warmup_enabled, m.status, m.health_score, m.created_at,
		       wc.id::text, wc.enabled, wc.daily_target, wc.ramp_increment,
		       wc.current_daily_cap, wc.reply_rate_percent, wc.warmup_tag
		FROM mailboxes m
		JOIN warmup_configs wc ON wc.mailbox_id = m.id AND wc.workspace_id = m.workspace_id
		WHERE m.status = 'active' AND m.warmup_enabled = true AND wc.enabled = true
		ORDER BY m.workspace_id, m.created_at ASC`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []WarmupMailbox
	for rows.Next() {
		var wm WarmupMailbox
		var imapHost *string
		var imapPort *int
		if err := rows.Scan(
			&wm.Mailbox.ID, &wm.Mailbox.WorkspaceID, &wm.Mailbox.Email, &wm.Mailbox.DisplayName, &wm.Mailbox.Provider,
			&wm.Mailbox.SMTPHost, &wm.Mailbox.SMTPPort, &wm.Mailbox.SMTPUseTLS,
			&imapHost, &imapPort, &wm.Mailbox.IMAPUseTLS,
			&wm.Mailbox.EncryptedCredentials, &wm.Mailbox.DailyLimit, &wm.Mailbox.WarmupEnabled,
			&wm.Mailbox.Status, &wm.Mailbox.HealthScore, &wm.Mailbox.CreatedAt,
			&wm.Config.ID, &wm.Config.Enabled, &wm.Config.DailyTarget, &wm.Config.RampIncrement,
			&wm.Config.CurrentDailyCap, &wm.Config.ReplyRatePercent, &wm.Config.WarmupTag,
		); err != nil {
			return nil, err
		}
		if imapHost != nil {
			wm.Mailbox.IMAPHost = *imapHost
		}
		if imapPort != nil {
			wm.Mailbox.IMAPPort = *imapPort
		}
		wm.Config.WorkspaceID = wm.Mailbox.WorkspaceID
		wm.Config.MailboxID = wm.Mailbox.ID
		out = append(out, wm)
	}
	return out, rows.Err()
}

// CountTodayWarmupSent returns how many warmup emails were sent/queued today (UTC) by mailboxID.
func (s *PostgresStore) CountTodayWarmupSent(ctx context.Context, workspaceID, mailboxID string) (int, error) {
	wsUUID, err := uuid.Parse(workspaceID)
	if err != nil {
		return 0, err
	}
	mbUUID, err := uuid.Parse(mailboxID)
	if err != nil {
		return 0, err
	}
	var count int
	err = s.pool.QueryRow(ctx, `
		SELECT COUNT(*)
		FROM warmup_logs
		WHERE workspace_id = $1
		  AND mailbox_id = $2
		  AND direction IN ('sent', 'replied')
		  AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'`,
		wsUUID, mbUUID,
	).Scan(&count)
	return count, err
}

// EnqueueWarmupSend creates send_jobs and warmup_logs rows inside a single transaction.
func (s *PostgresStore) EnqueueWarmupSend(ctx context.Context, p WarmupEnqueueParams) error {
	wsUUID, err := uuid.Parse(p.WorkspaceID)
	if err != nil {
		return err
	}
	sjUUID, err := uuid.Parse(p.SendJobID)
	if err != nil {
		return err
	}
	mbUUID, err := uuid.Parse(p.MailboxID)
	if err != nil {
		return err
	}
	var peerUUID *uuid.UUID
	if p.PeerID != "" {
		if parsed, err := uuid.Parse(p.PeerID); err == nil {
			peerUUID = &parsed
		}
	}

	var inReplyToPtr, refsPtr *string
	if p.InReplyTo != "" {
		inReplyToPtr = &p.InReplyTo
	}
	if p.References != "" {
		refsPtr = &p.References
	}
	dir := p.Direction
	if dir == "" {
		dir = "sent"
	}

	tx, err := s.pool.BeginTx(ctx, pgx.TxOptions{})
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	_, err = tx.Exec(ctx, `
		INSERT INTO send_jobs (
			id, workspace_id, mailbox_id, to_email, subject, body_text,
			rfc_message_id, in_reply_to, references_header, is_warmup, status
		) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, true, 'queued')`,
		sjUUID, wsUUID, mbUUID, p.ToEmail, p.Subject, p.BodyText,
		p.RFCMessageID, inReplyToPtr, refsPtr,
	)
	if err != nil {
		return fmt.Errorf("insert warmup send_job: %w", err)
	}

	_, err = tx.Exec(ctx, `
		INSERT INTO warmup_logs (
			workspace_id, mailbox_id, peer_mailbox_id, direction, rfc_message_id, status, details
		) VALUES ($1, $2, $3, $4, $5, 'queued', '{}'::jsonb)`,
		wsUUID, mbUUID, peerUUID, dir, p.RFCMessageID,
	)
	if err != nil {
		return fmt.Errorf("insert warmup_log: %w", err)
	}

	return tx.Commit(ctx)
}

// RecordWarmupInboundLog inserts a landed_inbox or landed_spam log if not already recorded for that mailbox+message.
func (s *PostgresStore) RecordWarmupInboundLog(ctx context.Context, workspaceID, mailboxID, peerMailboxID, direction, rfcMessageID, status string, details map[string]any) error {
	wsUUID, err := uuid.Parse(workspaceID)
	if err != nil {
		return err
	}
	mbUUID, err := uuid.Parse(mailboxID)
	if err != nil {
		return err
	}
	var peerUUID *uuid.UUID
	if peerMailboxID != "" {
		if parsed, err := uuid.Parse(peerMailboxID); err == nil {
			peerUUID = &parsed
		}
	}
	if details == nil {
		details = map[string]any{}
	}
	detailsJSON, _ := json.Marshal(details)

	if rfcMessageID != "" {
		var exists bool
		err = s.pool.QueryRow(ctx, `
			SELECT EXISTS(
				SELECT 1 FROM warmup_logs
				WHERE workspace_id = $1 AND mailbox_id = $2 AND rfc_message_id = $3 AND status = $4
			)`,
			wsUUID, mbUUID, rfcMessageID, status,
		).Scan(&exists)
		if err == nil && exists {
			return nil
		}
	}

	_, err = s.pool.Exec(ctx, `
		INSERT INTO warmup_logs (
			workspace_id, mailbox_id, peer_mailbox_id, direction, rfc_message_id, status, details
		) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)`,
		wsUUID, mbUUID, peerUUID, direction, rfcMessageID, status, string(detailsJSON),
	)
	return err
}

// FindMailboxByEmailInWorkspace finds a mailbox inside the same workspace by email address.
func (s *PostgresStore) FindMailboxByEmailInWorkspace(ctx context.Context, workspaceID, email string) (*Mailbox, error) {
	wsUUID, err := uuid.Parse(workspaceID)
	if err != nil {
		return nil, err
	}
	var m Mailbox
	var imapHost *string
	var imapPort *int
	err = s.pool.QueryRow(ctx, `
		SELECT id::text, workspace_id::text, email, display_name, provider,
		       smtp_host, smtp_port, smtp_use_tls,
		       imap_host, imap_port, imap_use_tls,
		       encrypted_credentials, daily_limit, warmup_enabled, status, health_score, created_at
		FROM mailboxes
		WHERE workspace_id = $1 AND lower(email) = lower($2)
		LIMIT 1`,
		wsUUID, strings.TrimSpace(email),
	).Scan(
		&m.ID, &m.WorkspaceID, &m.Email, &m.DisplayName, &m.Provider,
		&m.SMTPHost, &m.SMTPPort, &m.SMTPUseTLS,
		&imapHost, &imapPort, &m.IMAPUseTLS,
		&m.EncryptedCredentials, &m.DailyLimit, &m.WarmupEnabled, &m.Status, &m.HealthScore, &m.CreatedAt,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if imapHost != nil {
		m.IMAPHost = *imapHost
	}
	if imapPort != nil {
		m.IMAPPort = *imapPort
	}
	return &m, nil
}
