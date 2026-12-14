package warmup

import (
	"context"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/imap"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// Store abstracts Postgres and Redis calls required by the warmup Engine.
type Store interface {
	ListWarmupEnabledMailboxes(ctx context.Context) ([]store.WarmupMailbox, error)
	CountTodayWarmupSent(ctx context.Context, workspaceID, mailboxID string) (int, error)
	GetMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error)
	EnqueueWarmupSend(ctx context.Context, params store.WarmupEnqueueParams) error
	PushSendJob(ctx context.Context, job store.SendJobMessage) (string, error)
	RecordWarmupInboundLog(ctx context.Context, workspaceID, mailboxID, peerMailboxID, direction, rfcMessageID, status string, details map[string]any) error
	FindMailboxByEmailInWorkspace(ctx context.Context, workspaceID, email string) (*store.Mailbox, error)
	GetWarmupConfig(ctx context.Context, workspaceID, mailboxID string) (*store.WarmupConfig, error)
}

type combinedStore struct {
	pg  *store.PostgresStore
	rdb *store.RedisStore
}

func (c *combinedStore) ListWarmupEnabledMailboxes(ctx context.Context) ([]store.WarmupMailbox, error) {
	return c.pg.ListWarmupEnabledMailboxes(ctx)
}
func (c *combinedStore) CountTodayWarmupSent(ctx context.Context, workspaceID, mailboxID string) (int, error) {
	return c.pg.CountTodayWarmupSent(ctx, workspaceID, mailboxID)
}
func (c *combinedStore) GetMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error) {
	return c.rdb.GetMailboxDailySent(ctx, mailboxID, now)
}
func (c *combinedStore) EnqueueWarmupSend(ctx context.Context, params store.WarmupEnqueueParams) error {
	return c.pg.EnqueueWarmupSend(ctx, params)
}
func (c *combinedStore) PushSendJob(ctx context.Context, job store.SendJobMessage) (string, error) {
	return c.rdb.PushSendJob(ctx, job)
}
func (c *combinedStore) RecordWarmupInboundLog(ctx context.Context, workspaceID, mailboxID, peerMailboxID, direction, rfcMessageID, status string, details map[string]any) error {
	return c.pg.RecordWarmupInboundLog(ctx, workspaceID, mailboxID, peerMailboxID, direction, rfcMessageID, status, details)
}
func (c *combinedStore) FindMailboxByEmailInWorkspace(ctx context.Context, workspaceID, email string) (*store.Mailbox, error) {
	return c.pg.FindMailboxByEmailInWorkspace(ctx, workspaceID, email)
}
func (c *combinedStore) GetWarmupConfig(ctx context.Context, workspaceID, mailboxID string) (*store.WarmupConfig, error) {
	return c.pg.GetWarmupConfig(ctx, workspaceID, mailboxID)
}

// NewCombinedStore binds PostgresStore and RedisStore into a warmup.Store.
func NewCombinedStore(pg *store.PostgresStore, rdb *store.RedisStore) Store {
	return &combinedStore{pg: pg, rdb: rdb}
}

// SpamRescuer abstracts IMAP spam-folder rescue for testability.
type SpamRescuer func(ctx context.Context, vault *crypto.Vault, mb store.Mailbox, warmupTag string, insecureTLS bool) ([]imap.RescuedMessage, error)

// Engine runs the Phase 2 peer warmup ring, spam-folder rescue, and auto-replies.
type Engine struct {
	Store        Store
	Vault        *crypto.Vault
	Metrics      *health.Metrics
	TickInterval time.Duration
	InsecureTLS  bool
	Rescuer      SpamRescuer
	Now          func() time.Time
	Logger       *slog.Logger
}

// NewEngine creates a warmup Engine configured from env settings.
func NewEngine(
	cfg *config.Config,
	st Store,
	vault *crypto.Vault,
	metrics *health.Metrics,
	logger *slog.Logger,
) *Engine {
	return &Engine{
		Store:        st,
		Vault:        vault,
		Metrics:      metrics,
		TickInterval: cfg.WarmupTickInterval,
		InsecureTLS:  cfg.SMTPTLSInsecureSkip,
		Rescuer:      RescueSpamForMailbox,
		Now:          func() time.Time { return time.Now().UTC() },
		Logger:       logger,
	}
}

// Run executes Tick periodically until ctx is cancelled.
func (e *Engine) Run(ctx context.Context) error {
	interval := e.TickInterval
	if interval <= 0 {
		interval = 60 * time.Second
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			if err := e.Tick(ctx); err != nil && e.Logger != nil && ctx.Err() == nil {
				e.Logger.Warn("warmup tick error", "error", err)
			}
		}
	}
}

// Tick executes one pass of peer ring warmup queueing and IMAP spam rescue.
func (e *Engine) Tick(ctx context.Context) error {
	pool, err := e.Store.ListWarmupEnabledMailboxes(ctx)
	if err != nil {
		return err
	}
	if len(pool) == 0 {
		return nil
	}
	nowFn := e.Now
	if nowFn == nil {
		nowFn = func() time.Time { return time.Now().UTC() }
	}
	now := nowFn()

	rescuer := e.Rescuer
	if rescuer == nil {
		rescuer = RescueSpamForMailbox
	}

	for i, sender := range pool {
		tag := sender.Config.WarmupTag
		if tag == "" {
			tag = "OLK-WARMUP"
		}

		// 1. Rescue warmup messages from IMAP Spam/Junk folders.
		if sender.Mailbox.IMAPHost != "" && !strings.EqualFold(sender.Mailbox.Provider, "mailpit") {
			rescued, err := rescuer(ctx, e.Vault, sender.Mailbox, tag, e.InsecureTLS)
			if err != nil && e.Logger != nil {
				e.Logger.Debug("warmup spam rescue failed", "mailbox", sender.Mailbox.Email, "error", err)
			}
			for _, msg := range rescued {
				var peerID string
				if msg.FromEmail != "" {
					if peer, err := e.Store.FindMailboxByEmailInWorkspace(ctx, sender.Mailbox.WorkspaceID, msg.FromEmail); err == nil && peer != nil {
						peerID = peer.ID
					}
				}
				_ = e.Store.RecordWarmupInboundLog(
					ctx,
					sender.Mailbox.WorkspaceID,
					sender.Mailbox.ID,
					peerID,
					"received",
					msg.RFCMessageID,
					"landed_spam",
					map[string]any{"rescued": true, "folder": msg.Folder},
				)
				if e.Metrics != nil {
					e.Metrics.WarmupRescues.Add(1)
				}
			}
		}

		// 2. Enqueue at most 1 peer ring warmup send per mailbox per tick if daily budget allows.
		peer, ok := SelectPeerMailbox(sender, pool, i+int(now.Minute()))
		if !ok {
			continue
		}
		redisSent, err := e.Store.GetMailboxDailySent(ctx, sender.Mailbox.ID, now)
		if err != nil {
			continue
		}
		warmupSent, err := e.Store.CountTodayWarmupSent(ctx, sender.Mailbox.WorkspaceID, sender.Mailbox.ID)
		if err != nil {
			continue
		}
		if WarmupDailyBudget(sender.Mailbox, sender.Config, redisSent, warmupSent) <= 0 {
			continue
		}

		sendJobID := uuid.NewString()
		token := sendJobID[:8]
		domain := "openlistkit.local"
		if parts := strings.SplitN(sender.Mailbox.Email, "@", 2); len(parts) == 2 && parts[1] != "" {
			domain = parts[1]
		}
		rfcMsgID := fmt.Sprintf("<warmup-%s@%s>", sendJobID, domain)
		subject, body := BuildWarmupEmail(sender, peer, tag, token)

		if err := e.Store.EnqueueWarmupSend(ctx, store.WarmupEnqueueParams{
			SendJobID:    sendJobID,
			WorkspaceID:  sender.Mailbox.WorkspaceID,
			MailboxID:    sender.Mailbox.ID,
			PeerID:       peer.Mailbox.ID,
			ToEmail:      peer.Mailbox.Email,
			Subject:      subject,
			BodyText:     body,
			RFCMessageID: rfcMsgID,
			Direction:    "sent",
		}); err != nil {
			continue
		}

		_, _ = e.Store.PushSendJob(ctx, store.SendJobMessage{
			SendJobID:   sendJobID,
			WorkspaceID: sender.Mailbox.WorkspaceID,
			MailboxID:   sender.Mailbox.ID,
			ToEmail:     peer.Mailbox.Email,
			Subject:     subject,
			BodyText:    body,
			MessageID:   rfcMsgID,
			IsWarmup:    true,
		})
	}
	return nil
}

// HandleInboundWarmup records landed_inbox and optionally schedules a threaded warmup reply.
func (e *Engine) HandleInboundWarmup(ctx context.Context, mb store.Mailbox, parsed *imap.ParsedInbound) {
	if parsed == nil {
		return
	}
	var peerID string
	var peer *store.Mailbox
	if parsed.FromEmail != "" {
		if p, err := e.Store.FindMailboxByEmailInWorkspace(ctx, mb.WorkspaceID, parsed.FromEmail); err == nil && p != nil {
			peer = p
			peerID = p.ID
		}
	}

	_ = e.Store.RecordWarmupInboundLog(
		ctx,
		mb.WorkspaceID,
		mb.ID,
		peerID,
		"received",
		parsed.RFCMessageID,
		"landed_inbox",
		map[string]any{"from_email": parsed.FromEmail},
	)

	if !mb.WarmupEnabled || peer == nil {
		return
	}
	cfg, err := e.Store.GetWarmupConfig(ctx, mb.WorkspaceID, mb.ID)
	if err != nil || cfg == nil || !cfg.Enabled {
		return
	}
	if !ShouldAutoReply(cfg.ReplyRatePercent, parsed.InReplyTo, parsed.RFCMessageID) {
		return
	}

	nowFn := e.Now
	if nowFn == nil {
		nowFn = func() time.Time { return time.Now().UTC() }
	}
	now := nowFn()

	redisSent, err := e.Store.GetMailboxDailySent(ctx, mb.ID, now)
	if err != nil {
		return
	}
	warmupSent, err := e.Store.CountTodayWarmupSent(ctx, mb.WorkspaceID, mb.ID)
	if err != nil {
		return
	}
	if WarmupDailyBudget(mb, *cfg, redisSent, warmupSent) <= 0 {
		return
	}

	sendJobID := uuid.NewString()
	domain := "openlistkit.local"
	if parts := strings.SplitN(mb.Email, "@", 2); len(parts) == 2 && parts[1] != "" {
		domain = parts[1]
	}
	rfcMsgID := fmt.Sprintf("<warmup-reply-%s@%s>", sendJobID, domain)
	subject := parsed.Subject
	if !strings.HasPrefix(strings.ToLower(subject), "re:") {
		subject = "Re: " + subject
	}
	refs := strings.TrimSpace(strings.TrimSpace(parsed.References) + " " + strings.TrimSpace(parsed.RFCMessageID))
	body := fmt.Sprintf("Thanks for the note! Confirmed on my end.\n\nRef: %s", cfg.WarmupTag)

	if err := e.Store.EnqueueWarmupSend(ctx, store.WarmupEnqueueParams{
		SendJobID:    sendJobID,
		WorkspaceID:  mb.WorkspaceID,
		MailboxID:    mb.ID,
		PeerID:       peer.ID,
		ToEmail:      peer.Email,
		Subject:      subject,
		BodyText:     body,
		RFCMessageID: rfcMsgID,
		InReplyTo:    parsed.RFCMessageID,
		References:   refs,
		Direction:    "replied",
	}); err != nil {
		return
	}

	_, _ = e.Store.PushSendJob(ctx, store.SendJobMessage{
		SendJobID:   sendJobID,
		WorkspaceID: mb.WorkspaceID,
		MailboxID:   mb.ID,
		ToEmail:     peer.Email,
		Subject:     subject,
		BodyText:    body,
		MessageID:   rfcMsgID,
		InReplyTo:   parsed.RFCMessageID,
		References:  refs,
		IsWarmup:    true,
	})
}
