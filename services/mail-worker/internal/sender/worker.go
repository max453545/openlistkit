package sender

import (
	"context"
	"fmt"
	"log/slog"
	"math"
	"math/rand"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
	"github.com/redis/go-redis/v9"
)

// Store abstracts Postgres and Redis operations required by the SMTP sender Engine.
type Store interface {
	IsSuppressed(ctx context.Context, workspaceID, email string) (bool, error)
	GetMailbox(ctx context.Context, workspaceID, mailboxID string) (*store.Mailbox, error)
	GetSendJob(ctx context.Context, workspaceID, sendJobID string) (*store.SendJobRow, error)
	GetWarmupConfig(ctx context.Context, workspaceID, mailboxID string) (*store.WarmupConfig, error)
	GetMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error)
	IncrMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error)
	GetTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error)
	IncrTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error)
	MarkSendJobStatus(ctx context.Context, workspaceID, sendJobID, status, errMsg string, incAttempt bool) error
	RecordSendSuccess(ctx context.Context, p store.SendSuccessParams) error
	MarkWarmupLogFailed(ctx context.Context, workspaceID, rfcMessageID, reason string) error
}

type combinedStore struct {
	pg  *store.PostgresStore
	rdb *store.RedisStore
}

func (c *combinedStore) IsSuppressed(ctx context.Context, workspaceID, email string) (bool, error) {
	return c.pg.IsSuppressed(ctx, workspaceID, email)
}
func (c *combinedStore) GetMailbox(ctx context.Context, workspaceID, mailboxID string) (*store.Mailbox, error) {
	return c.pg.GetMailbox(ctx, workspaceID, mailboxID)
}
func (c *combinedStore) GetSendJob(ctx context.Context, workspaceID, sendJobID string) (*store.SendJobRow, error) {
	return c.pg.GetSendJob(ctx, workspaceID, sendJobID)
}
func (c *combinedStore) GetWarmupConfig(ctx context.Context, workspaceID, mailboxID string) (*store.WarmupConfig, error) {
	return c.pg.GetWarmupConfig(ctx, workspaceID, mailboxID)
}
func (c *combinedStore) GetMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error) {
	return c.rdb.GetMailboxDailySent(ctx, mailboxID, now)
}
func (c *combinedStore) IncrMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error) {
	return c.rdb.IncrMailboxDailySent(ctx, mailboxID, now)
}
func (c *combinedStore) GetTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	return c.rdb.GetTenantDailySent(ctx, workspaceID, tenantKey, now)
}
func (c *combinedStore) IncrTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	return c.rdb.IncrTenantDailySent(ctx, workspaceID, tenantKey, now)
}
func (c *combinedStore) MarkSendJobStatus(ctx context.Context, workspaceID, sendJobID, status, errMsg string, incAttempt bool) error {
	return c.pg.MarkSendJobStatus(ctx, workspaceID, sendJobID, status, errMsg, incAttempt)
}
func (c *combinedStore) RecordSendSuccess(ctx context.Context, p store.SendSuccessParams) error {
	return c.pg.RecordSendSuccess(ctx, p)
}
func (c *combinedStore) MarkWarmupLogFailed(ctx context.Context, workspaceID, rfcMessageID, reason string) error {
	return c.pg.MarkWarmupLogFailed(ctx, workspaceID, rfcMessageID, reason)
}

// NewCombinedStore binds PostgresStore and RedisStore into a sender Store.
func NewCombinedStore(pg *store.PostgresStore, rdb *store.RedisStore) Store {
	return &combinedStore{pg: pg, rdb: rdb}
}

// Engine executes pre-send guardrails, MIME/spintax rendering, and SMTP delivery.
type Engine struct {
	Store                Store
	Vault                *crypto.Vault
	Transport            Transport
	Metrics              *health.Metrics
	EnforceRampupCeiling bool
	JitterMin            time.Duration
	JitterMax            time.Duration
	Sleep                func(context.Context, time.Duration) error
	RandIntn             func(int) int
	Now                  func() time.Time
	Logger               *slog.Logger

	mbMu    sync.Mutex
	mbLocks map[string]*sync.Mutex
}

func sleepWithContext(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return nil
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

// NewEngine creates a sender Engine wired from runtime config.
func NewEngine(cfg *config.Config, st Store, vault *crypto.Vault, metrics *health.Metrics, logger *slog.Logger) *Engine {
	jitterMin := time.Duration(cfg.SMTPSendJitterMinMS) * time.Millisecond
	jitterMax := time.Duration(cfg.SMTPSendJitterMaxMS) * time.Millisecond
	if jitterMin < 0 {
		jitterMin = 0
	}
	if jitterMax < 0 {
		jitterMax = 0
	}
	if jitterMax < jitterMin {
		jitterMax = jitterMin
	}

	return &Engine{
		Store: st,
		Vault: vault,
		Transport: &NetSMTPTransport{
			DefaultHost:        cfg.SMTPDefaultHost,
			DefaultPort:        cfg.SMTPDefaultPort,
			HeloDomain:         cfg.SMTPHeloDomain,
			Timeout:            15 * time.Second,
			InsecureSkipVerify: cfg.SMTPTLSInsecureSkip,
		},
		Metrics:              metrics,
		EnforceRampupCeiling: cfg.EnforceRampupCeiling,
		JitterMin:            jitterMin,
		JitterMax:            jitterMax,
		Sleep:                sleepWithContext,
		RandIntn:             rand.Intn,
		Now:                  func() time.Time { return time.Now().UTC() },
		Logger:               logger,
		mbLocks:              make(map[string]*sync.Mutex),
	}
}

func (e *Engine) computeJitterDelay() time.Duration {
	if e.JitterMax <= 0 {
		return 0
	}
	min := e.JitterMin
	if min < 0 {
		min = 0
	}
	if e.JitterMax <= min {
		return min
	}
	span := e.JitterMax - min
	randFn := e.RandIntn
	if randFn == nil {
		randFn = rand.Intn
	}
	var maxN int
	if int64(span) >= int64(math.MaxInt) {
		maxN = math.MaxInt
	} else {
		maxN = int(span) + 1
	}
	if maxN <= 0 {
		return min
	}
	offset := randFn(maxN)
	if offset < 0 {
		offset = 0
	}
	delay := min + time.Duration(offset)
	if delay > e.JitterMax {
		delay = e.JitterMax
	}
	return delay
}

func (e *Engine) lockMailbox(mailboxID string) func() {
	e.mbMu.Lock()
	if e.mbLocks == nil {
		e.mbLocks = make(map[string]*sync.Mutex)
	}
	mu, ok := e.mbLocks[mailboxID]
	if !ok {
		mu = &sync.Mutex{}
		e.mbLocks[mailboxID] = mu
	}
	e.mbMu.Unlock()

	mu.Lock()
	return mu.Unlock
}

// ProcessSendJob enforces suppression + daily rate limits, decrypts mailbox credentials,
// renders spintax and RFC 5322/8058 MIME, delivers via SMTP, and records outcomes.
func (e *Engine) ProcessSendJob(ctx context.Context, job store.SendJobMessage) (string, error) {
	nowFn := e.Now
	if nowFn == nil {
		nowFn = func() time.Time { return time.Now().UTC() }
	}
	now := nowFn()

	// Idempotency guard: if send_jobs already marked sent, skip re-sending.
	var contactID string
	if sj, err := e.Store.GetSendJob(ctx, job.WorkspaceID, job.SendJobID); err == nil && sj != nil {
		if sj.Status == "sent" {
			return "sent", nil
		}
		contactID = sj.ContactID
	}

	// 1. Pre-send suppression guardrail.
	suppressed, err := e.Store.IsSuppressed(ctx, job.WorkspaceID, job.ToEmail)
	if err != nil {
		return "", fmt.Errorf("check suppression: %w", err)
	}
	if suppressed {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "suppressed", "recipient in suppression_entries", false)
		if e.Metrics != nil {
			e.Metrics.RecordSend("suppressed")
		}
		return "suppressed", nil
	}

	// Serialize per-mailbox rate-limit check + SMTP dispatch + INCR.
	unlock := e.lockMailbox(job.MailboxID)
	defer unlock()

	// 2. Load mailbox & check active state.
	mailbox, err := e.Store.GetMailbox(ctx, job.WorkspaceID, job.MailboxID)
	if err != nil {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "failed", "mailbox lookup failed: "+err.Error(), true)
		if e.Metrics != nil {
			e.Metrics.RecordSend("failed")
		}
		return "failed", fmt.Errorf("get mailbox: %w", err)
	}
	if mailbox.Status != "active" {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "failed", "mailbox is not active: "+mailbox.Status, true)
		if e.Metrics != nil {
			e.Metrics.RecordSend("failed")
		}
		return "failed", nil
	}

	// 3. Daily mailbox rate limit + ramp-up ceiling check.
	var warmupCfg *store.WarmupConfig
	if job.IsWarmup {
		warmupCfg, _ = e.Store.GetWarmupConfig(ctx, job.WorkspaceID, job.MailboxID)
	}
	sentToday, err := e.Store.GetMailboxDailySent(ctx, job.MailboxID, now)
	if err != nil {
		return "", fmt.Errorf("get mailbox daily sent: %w", err)
	}
	effectiveLimit := EffectiveDailyLimit(*mailbox, warmupCfg, e.EnforceRampupCeiling, job.IsWarmup, now)
	if int(sentToday) >= effectiveLimit {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "skipped_ratelimit", fmt.Sprintf("daily limit reached (%d/%d)", sentToday, effectiveLimit), false)
		if e.Metrics != nil {
			e.Metrics.RecordSend("skipped_ratelimit")
		}
		return "skipped_ratelimit", nil
	}

	// 3b. Per-tenant TERRL daily cap check (e.g. M365 shared tenant ceiling across 100 inboxes).
	if mailbox.TenantKey != "" && mailbox.TenantDailyLimit > 0 {
		tenantSentToday, err := e.Store.GetTenantDailySent(ctx, job.WorkspaceID, mailbox.TenantKey, now)
		if err != nil {
			return "", fmt.Errorf("get tenant daily sent: %w", err)
		}
		if int(tenantSentToday) >= mailbox.TenantDailyLimit {
			_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "skipped_ratelimit", fmt.Sprintf("tenant daily limit reached (%d/%d)", tenantSentToday, mailbox.TenantDailyLimit), false)
			if e.Metrics != nil {
				e.Metrics.RecordSend("skipped_ratelimit")
			}
			return "skipped_ratelimit", nil
		}
	}

	// 4. Decrypt mailbox credentials with workspace_id AAD.
	var creds crypto.MailboxCredentials
	if strings.TrimSpace(mailbox.EncryptedCredentials) != "" {
		creds, err = e.Vault.DecryptCredentials(job.WorkspaceID, mailbox.EncryptedCredentials)
		if err != nil {
			_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "failed", "vault decrypt failed: "+err.Error(), true)
			if e.Metrics != nil {
				e.Metrics.RecordSend("failed")
			}
			return "failed", fmt.Errorf("decrypt credentials: %w", err)
		}
	}

	// 5. Render spintax per send job.
	renderedSubject := RenderSpintax(job.Subject, job.SendJobID)
	renderedBody := RenderSpintax(job.BodyText, job.SendJobID)

	msgID := job.MessageID
	if strings.TrimSpace(msgID) == "" {
		domain := "openlistkit.local"
		if parts := strings.SplitN(mailbox.Email, "@", 2); len(parts) == 2 && parts[1] != "" {
			domain = parts[1]
		}
		msgID = fmt.Sprintf("<%s@%s>", uuid.NewString(), domain)
	}

	warmupTag := "OLK-WARMUP"
	if warmupCfg != nil && warmupCfg.WarmupTag != "" {
		warmupTag = warmupCfg.WarmupTag
	}

	rawMIME, finalMsgID, err := BuildPlaintextMIME(EmailParams{
		FromName:       mailbox.DisplayName,
		FromEmail:      mailbox.Email,
		ToEmail:        job.ToEmail,
		Subject:        renderedSubject,
		BodyText:       renderedBody,
		MessageID:      msgID,
		InReplyTo:      job.InReplyTo,
		References:     job.References,
		UnsubscribeURL: job.UnsubscribeURL,
		IsWarmup:       job.IsWarmup,
		WarmupTag:      warmupTag,
		Date:           now,
	})
	if err != nil {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "failed", "mime build failed: "+err.Error(), true)
		if e.Metrics != nil {
			e.Metrics.RecordSend("failed")
		}
		return "failed", err
	}

	// 6. Optional human-like randomized SMTP send jitter right before delivery.
	if delay := e.computeJitterDelay(); delay > 0 {
		sleepFn := e.Sleep
		if sleepFn == nil {
			sleepFn = sleepWithContext
		}
		if err := sleepFn(ctx, delay); err != nil {
			return "", err
		}
		if e.Metrics != nil {
			e.Metrics.SendJitterApplied.Add(1)
		}
	}

	// 7. Deliver via SMTP.
	if err := e.Transport.Send(ctx, *mailbox, creds, SMTPMessage{
		FromEmail: mailbox.Email,
		ToEmail:   job.ToEmail,
		RawMIME:   rawMIME,
	}); err != nil {
		_ = e.Store.MarkSendJobStatus(ctx, job.WorkspaceID, job.SendJobID, "failed", err.Error(), true)
		if job.IsWarmup {
			_ = e.Store.MarkWarmupLogFailed(ctx, job.WorkspaceID, finalMsgID, err.Error())
		}
		if e.Metrics != nil {
			e.Metrics.RecordSend("failed")
		}
		return "failed", err
	}

	// 8. Atomically increment ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD> (and tenant TERRL counter) and persist DB state.
	if _, err := e.Store.IncrMailboxDailySent(ctx, job.MailboxID, now); err != nil && e.Logger != nil {
		e.Logger.Warn("failed to increment ratelimit:inbox", "mailbox_id", job.MailboxID, "error", err)
	}
	if mailbox.TenantKey != "" {
		if _, err := e.Store.IncrTenantDailySent(ctx, job.WorkspaceID, mailbox.TenantKey, now); err != nil && e.Logger != nil {
			e.Logger.Warn("failed to increment ratelimit:tenant", "tenant_key", mailbox.TenantKey, "error", err)
		}
	}

	if err := e.Store.RecordSendSuccess(ctx, store.SendSuccessParams{
		SendJobID:        job.SendJobID,
		WorkspaceID:      job.WorkspaceID,
		CampaignID:       job.CampaignID,
		MailboxID:        job.MailboxID,
		ContactID:        contactID,
		FromEmail:        mailbox.Email,
		ToEmail:          job.ToEmail,
		Subject:          renderedSubject,
		BodyText:         renderedBody,
		RFCMessageID:     finalMsgID,
		InReplyTo:        job.InReplyTo,
		ReferencesHeader: job.References,
		IsWarmup:         job.IsWarmup,
	}); err != nil {
		return "sent", fmt.Errorf("record send success: %w", err)
	}

	if e.Metrics != nil {
		e.Metrics.RecordSend("sent")
		if job.IsWarmup {
			e.Metrics.WarmupSends.Add(1)
		}
	}
	return "sent", nil
}

// RunConsumer consumes stream:send_jobs via consumer group send-workers.
func RunConsumer(ctx context.Context, rdb *store.RedisStore, engine *Engine, concurrency int, logger *slog.Logger) error {
	if err := rdb.EnsureConsumerGroup(ctx, store.StreamSendJobs, store.SendConsumerGroup); err != nil {
		return err
	}
	if concurrency <= 0 {
		concurrency = 8
	}

	hostname, _ := os.Hostname()
	consumerName := hostname + "-send-" + strconv.Itoa(os.Getpid())

	msgCh := make(chan redis.XMessage, concurrency*2)
	var wg sync.WaitGroup
	for i := 0; i < concurrency; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for msg := range msgCh {
				job := parseSendStreamMessage(msg)
				if job.SendJobID == "" || job.WorkspaceID == "" || job.MailboxID == "" {
					_ = rdb.Client().XAck(ctx, store.StreamSendJobs, store.SendConsumerGroup, msg.ID).Err()
					continue
				}
				if _, err := engine.ProcessSendJob(ctx, job); err != nil && logger != nil {
					logger.Error("send job failed", "send_job_id", job.SendJobID, "to", job.ToEmail, "error", err)
				}
				// Ack after processing (terminal sent/suppressed/skipped_ratelimit/failed recorded in send_jobs).
				if err := rdb.Client().XAck(ctx, store.StreamSendJobs, store.SendConsumerGroup, msg.ID).Err(); err != nil && logger != nil {
					logger.Warn("xack send job failed", "stream_id", msg.ID, "error", err)
				}
			}
		}()
	}

	defer func() {
		close(msgCh)
		wg.Wait()
	}()

	reclaimPendingSend(ctx, rdb, consumerName, msgCh, logger)
	lastReclaim := time.Now()

	for {
		if ctx.Err() != nil {
			return nil
		}
		if time.Since(lastReclaim) > 30*time.Second {
			reclaimPendingSend(ctx, rdb, consumerName, msgCh, logger)
			lastReclaim = time.Now()
		}

		streams, err := rdb.Client().XReadGroup(ctx, &redis.XReadGroupArgs{
			Group:    store.SendConsumerGroup,
			Consumer: consumerName,
			Streams:  []string{store.StreamSendJobs, ">"},
			Count:    int64(concurrency),
			Block:    2 * time.Second,
		}).Result()
		if err != nil {
			if err == redis.Nil || ctx.Err() != nil {
				continue
			}
			if strings.Contains(err.Error(), "NOGROUP") {
				_ = rdb.EnsureConsumerGroup(ctx, store.StreamSendJobs, store.SendConsumerGroup)
			}
			if logger != nil {
				logger.Warn("xreadgroup send_jobs error", "error", err)
			}
			select {
			case <-ctx.Done():
				return nil
			case <-time.After(time.Second):
			}
			continue
		}

		for _, s := range streams {
			for _, msg := range s.Messages {
				select {
				case msgCh <- msg:
				case <-ctx.Done():
					return nil
				}
			}
		}
	}
}

func reclaimPendingSend(ctx context.Context, rdb *store.RedisStore, consumerName string, msgCh chan<- redis.XMessage, logger *slog.Logger) {
	msgs, _, err := rdb.Client().XAutoClaim(ctx, &redis.XAutoClaimArgs{
		Stream:   store.StreamSendJobs,
		Group:    store.SendConsumerGroup,
		Consumer: consumerName,
		MinIdle:  60 * time.Second,
		Start:    "0-0",
		Count:    20,
	}).Result()
	if err != nil {
		if logger != nil && ctx.Err() == nil {
			logger.Debug("xautoclaim send_jobs skipped", "error", err)
		}
		return
	}
	for _, msg := range msgs {
		select {
		case msgCh <- msg:
		case <-ctx.Done():
			return
		}
	}
}

func parseSendStreamMessage(msg redis.XMessage) store.SendJobMessage {
	get := func(key string) string {
		v, ok := msg.Values[key]
		if !ok || v == nil {
			return ""
		}
		if s, ok := v.(string); ok {
			return strings.TrimSpace(s)
		}
		return ""
	}
	isWarmup, _ := strconv.ParseBool(get("is_warmup"))

	return store.SendJobMessage{
		SendJobID:      get("send_job_id"),
		WorkspaceID:    get("workspace_id"),
		CampaignID:     get("campaign_id"),
		EnrollmentID:   get("enrollment_id"),
		MailboxID:      get("mailbox_id"),
		ToEmail:        get("to_email"),
		Subject:        get("subject"),
		BodyText:       get("body_text"),
		MessageID:      get("message_id"),
		InReplyTo:      get("in_reply_to"),
		References:     get("references"),
		UnsubscribeURL: get("unsubscribe_url"),
		IsWarmup:       isWarmup,
	}
}
