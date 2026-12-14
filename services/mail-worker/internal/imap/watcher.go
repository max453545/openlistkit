package imap

import (
	"context"
	"log/slog"
	"strings"
	"time"

	"github.com/emersion/go-imap/v2"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// WarmupHandler is invoked whenever the inbound watcher detects an OLK-WARMUP email.
type WarmupHandler func(ctx context.Context, mailbox store.Mailbox, parsed *ParsedInbound)

// Store abstracts Postgres and Redis operations needed by the inbound Watcher.
type Store interface {
	ListActiveMailboxes(ctx context.Context) ([]store.Mailbox, error)
	UpdateMailboxSyncedAt(ctx context.Context, mailboxID string, syncErr string) error
	ClaimMailpitSeen(ctx context.Context, mailboxID, mailpitMsgID string) (bool, error)
	PushInboundEvent(ctx context.Context, ev store.InboundEvent) (string, error)
}

type combinedStore struct {
	pg  *store.PostgresStore
	rdb *store.RedisStore
}

func (c *combinedStore) ListActiveMailboxes(ctx context.Context) ([]store.Mailbox, error) {
	return c.pg.ListActiveMailboxes(ctx)
}
func (c *combinedStore) UpdateMailboxSyncedAt(ctx context.Context, mailboxID string, syncErr string) error {
	return c.pg.UpdateMailboxSyncedAt(ctx, mailboxID, syncErr)
}
func (c *combinedStore) ClaimMailpitSeen(ctx context.Context, mailboxID, mailpitMsgID string) (bool, error) {
	return c.rdb.ClaimMailpitSeen(ctx, mailboxID, mailpitMsgID)
}
func (c *combinedStore) PushInboundEvent(ctx context.Context, ev store.InboundEvent) (string, error) {
	return c.rdb.PushInboundEvent(ctx, ev)
}

// NewCombinedStore wires PostgresStore and RedisStore into an imap.Store.
func NewCombinedStore(pg *store.PostgresStore, rdb *store.RedisStore) Store {
	return &combinedStore{pg: pg, rdb: rdb}
}

// Watcher periodically polls IMAP mailboxes and Mailpit API for replies, bounces, OOFs,
// and warmup threads, publishing normalized events to stream:inbound_events.
type Watcher struct {
	Store         Store
	Vault         *crypto.Vault
	Mailpit       *MailpitClient
	Metrics       *health.Metrics
	PollInterval  time.Duration
	InsecureTLS   bool
	WarmupHandler WarmupHandler
	Logger        *slog.Logger
}

// NewWatcher builds an inbound Watcher from runtime config.
func NewWatcher(
	cfg *config.Config,
	st Store,
	vault *crypto.Vault,
	metrics *health.Metrics,
	logger *slog.Logger,
) *Watcher {
	return &Watcher{
		Store:        st,
		Vault:        vault,
		Mailpit:      NewMailpitClient(cfg.MailpitAPIURL),
		Metrics:      metrics,
		PollInterval: cfg.IMAPPollInterval,
		InsecureTLS:  cfg.SMTPTLSInsecureSkip,
		Logger:       logger,
	}
}

// Run polls active mailboxes on PollInterval until ctx cancels.
func (w *Watcher) Run(ctx context.Context) error {
	interval := w.PollInterval
	if interval <= 0 {
		interval = 5 * time.Second
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	// Run an initial poll shortly after startup.
	if err := w.PollOnce(ctx); err != nil && w.Logger != nil && ctx.Err() == nil {
		w.Logger.Warn("initial inbound poll failed", "error", err)
	}

	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			if err := w.PollOnce(ctx); err != nil && w.Logger != nil && ctx.Err() == nil {
				w.Logger.Warn("inbound poll error", "error", err)
			}
		}
	}
}

// PollOnce scans all active Mailpit and IMAP mailboxes once.
func (w *Watcher) PollOnce(ctx context.Context) error {
	mailboxes, err := w.Store.ListActiveMailboxes(ctx)
	if err != nil {
		return err
	}
	if len(mailboxes) == 0 {
		return nil
	}

	var mailpitBoxes []store.Mailbox
	for _, mb := range mailboxes {
		if strings.EqualFold(mb.Provider, "mailpit") {
			mailpitBoxes = append(mailpitBoxes, mb)
			continue
		}
		if strings.TrimSpace(mb.IMAPHost) == "" {
			continue
		}
		if err := w.pollIMAPMailbox(ctx, mb); err != nil {
			_ = w.Store.UpdateMailboxSyncedAt(ctx, mb.ID, err.Error())
			if w.Logger != nil {
				w.Logger.Warn("imap mailbox poll failed", "mailbox", mb.Email, "error", err)
			}
		} else {
			_ = w.Store.UpdateMailboxSyncedAt(ctx, mb.ID, "")
		}
	}

	if len(mailpitBoxes) > 0 && w.Mailpit != nil {
		if err := w.pollMailpit(ctx, mailpitBoxes); err != nil && w.Logger != nil {
			w.Logger.Warn("mailpit inbound poll failed", "error", err)
		}
	}
	return nil
}

func (w *Watcher) pollMailpit(ctx context.Context, mailboxes []store.Mailbox) error {
	msgs, err := w.Mailpit.ListMessages(ctx, 50)
	if err != nil {
		return err
	}
	for _, mb := range mailboxes {
		var mbErr error
		for _, msg := range msgs {
			if !SummaryTargetsEmail(msg, mb.Email) {
				continue
			}
			claimed, err := w.Store.ClaimMailpitSeen(ctx, mb.ID, msg.ID)
			if err != nil || !claimed {
				continue
			}
			raw, err := w.Mailpit.GetRawMessage(ctx, msg.ID)
			if err != nil {
				mbErr = err
				continue
			}
			if err := w.publishRawMessage(ctx, mb, raw); err != nil {
				mbErr = err
			}
		}
		errMsg := ""
		if mbErr != nil {
			errMsg = mbErr.Error()
		}
		_ = w.Store.UpdateMailboxSyncedAt(ctx, mb.ID, errMsg)
	}
	return nil
}

func (w *Watcher) pollIMAPMailbox(ctx context.Context, mb store.Mailbox) error {
	var creds crypto.MailboxCredentials
	if strings.TrimSpace(mb.EncryptedCredentials) != "" && w.Vault != nil {
		var err error
		creds, err = w.Vault.DecryptCredentials(mb.WorkspaceID, mb.EncryptedCredentials)
		if err != nil {
			return err
		}
	}

	client, err := DialAndAuth(ctx, mb, creds, w.InsecureTLS, nil)
	if err != nil {
		return err
	}
	defer func() {
		_ = client.Logout().Wait()
		_ = client.Close()
	}()

	fetched, err := FetchUnseenMessages(client, "INBOX")
	if err != nil {
		return err
	}

	var seenUIDs []imap.UID
	for _, msg := range fetched {
		if err := w.publishRawMessage(ctx, mb, msg.Raw); err != nil {
			continue
		}
		seenUIDs = append(seenUIDs, msg.UID)
	}

	if len(seenUIDs) > 0 {
		_ = MarkSeen(client, seenUIDs)
	}
	return nil
}

func (w *Watcher) publishRawMessage(ctx context.Context, mb store.Mailbox, raw []byte) error {
	parsed, err := ParseAndClassify(raw, mb.Email, "OLK-WARMUP")
	if err != nil {
		return err
	}
	if parsed.ToEmail == "" {
		parsed.ToEmail = strings.ToLower(mb.Email)
	}

	_, err = w.Store.PushInboundEvent(ctx, store.InboundEvent{
		WorkspaceID:  mb.WorkspaceID,
		MailboxID:    mb.ID,
		EventType:    parsed.EventType,
		FromEmail:    parsed.FromEmail,
		ToEmail:      parsed.ToEmail,
		Subject:      parsed.Subject,
		BodyText:     parsed.BodyText,
		RFCMessageID: parsed.RFCMessageID,
		InReplyTo:    parsed.InReplyTo,
		References:   parsed.References,
		BounceCode:   parsed.BounceCode,
	})
	if err != nil {
		return err
	}

	if w.Metrics != nil {
		w.Metrics.RecordInboundEvent(parsed.EventType)
	}

	if parsed.EventType == "warmup_reply" && w.WarmupHandler != nil {
		w.WarmupHandler(ctx, mb, parsed)
	}
	return nil
}
