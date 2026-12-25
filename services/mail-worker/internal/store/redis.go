package store

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	"github.com/redis/go-redis/v9"
)

const (
	StreamVerifyJobs    = "stream:verify_jobs"
	VerifyConsumerGroup = "verify-workers"
	ZSetGreylistRetry   = "zset:greylist_retry"
	CacheCatchAllPrefix = "cache:catchall:"
	CatchAllTTL         = 604800 * time.Second

	StreamSendJobs    = "stream:send_jobs"
	SendConsumerGroup = "send-workers"

	StreamInboundEvents   = "stream:inbound_events"
	RateLimitInboxPrefix  = "ratelimit:inbox:"
	RateLimitTenantPrefix = "ratelimit:tenant:"
	RateLimitTTL          = 172800 * time.Second
)

// GreylistEntry represents the JSON member stored in zset:greylist_retry.
type GreylistEntry struct {
	JobID               string `json:"job_id"`
	WorkspaceID         string `json:"workspace_id"`
	ContactID           string `json:"contact_id"`
	Email               string `json:"email"`
	AllowExternalPlugin bool   `json:"allow_external_plugin"`
	Attempt             int    `json:"attempt"`
}

// CatchAllCacheEntry matches SPEC.md cache:catchall:<domain> JSON schema.
type CatchAllCacheEntry struct {
	IsCatchAll bool   `json:"is_catch_all"`
	MXProvider string `json:"mx_provider"`
	CheckedAt  string `json:"checked_at"`
}

// InboundEvent mirrors the fields pushed to stream:inbound_events.
type InboundEvent struct {
	WorkspaceID  string
	MailboxID    string
	EventType    string
	FromEmail    string
	ToEmail      string
	Subject      string
	BodyText     string
	RFCMessageID string
	InReplyTo    string
	References   string
	BounceCode   string
}

// SendJobMessage mirrors the fields read from stream:send_jobs.
type SendJobMessage struct {
	SendJobID      string
	WorkspaceID    string
	CampaignID     string
	EnrollmentID   string
	MailboxID      string
	ToEmail        string
	Subject        string
	BodyText       string
	MessageID      string
	InReplyTo      string
	References     string
	UnsubscribeURL string
	IsWarmup       bool
}

// RedisStore wraps go-redis for Streams, Greylist ZSET, Catch-All cache, and Inbox rate limits.
type RedisStore struct {
	client *redis.Client
}

// NewRedisStore parses redisURL and builds a RedisStore.
func NewRedisStore(redisURL string) (*RedisStore, error) {
	opts, err := redis.ParseURL(redisURL)
	if err != nil {
		return nil, fmt.Errorf("parse redis url: %w", err)
	}
	return &RedisStore{client: redis.NewClient(opts)}, nil
}

// NewRedisStoreFromClient wraps an existing redis.Client (useful in tests).
func NewRedisStoreFromClient(client *redis.Client) *RedisStore {
	return &RedisStore{client: client}
}

// Client exposes the underlying *redis.Client.
func (r *RedisStore) Client() *redis.Client {
	return r.client
}

// Ping checks Redis liveness for /healthz.
func (r *RedisStore) Ping(ctx context.Context) error {
	return r.client.Ping(ctx).Err()
}

// Close closes the Redis client.
func (r *RedisStore) Close() error {
	if r.client != nil {
		return r.client.Close()
	}
	return nil
}

// EnsureConsumerGroup ensures stream and consumer group exist (`XGROUP CREATE ... 0 MKSTREAM`).
func (r *RedisStore) EnsureConsumerGroup(ctx context.Context, stream, group string) error {
	err := r.client.XGroupCreateMkStream(ctx, stream, group, "0").Err()
	if err != nil && !strings.Contains(err.Error(), "BUSYGROUP") {
		return fmt.Errorf("xgroup create %s/%s: %w", stream, group, err)
	}
	return nil
}

// GetCatchAllCache fetches cache:catchall:<lowercased_domain>.
func (r *RedisStore) GetCatchAllCache(ctx context.Context, domain string) (*CatchAllCacheEntry, error) {
	key := CacheCatchAllPrefix + strings.ToLower(strings.TrimSpace(domain))
	val, err := r.client.Get(ctx, key).Result()
	if errors.Is(err, redis.Nil) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var entry CatchAllCacheEntry
	if err := json.Unmarshal([]byte(val), &entry); err != nil {
		return nil, err
	}
	return &entry, nil
}

// SetCatchAllCache writes cache:catchall:<lowercased_domain> with 604800s TTL.
func (r *RedisStore) SetCatchAllCache(ctx context.Context, domain string, entry CatchAllCacheEntry) error {
	key := CacheCatchAllPrefix + strings.ToLower(strings.TrimSpace(domain))
	if entry.CheckedAt == "" {
		entry.CheckedAt = time.Now().UTC().Format(time.RFC3339)
	}
	raw, err := json.Marshal(entry)
	if err != nil {
		return err
	}
	return r.client.Set(ctx, key, string(raw), CatchAllTTL).Err()
}

// EnqueueGreylistRetry adds an entry to zset:greylist_retry with retry timestamp score.
func (r *RedisStore) EnqueueGreylistRetry(ctx context.Context, entry GreylistEntry, retryAt time.Time) error {
	raw, err := json.Marshal(entry)
	if err != nil {
		return err
	}
	return r.client.ZAdd(ctx, ZSetGreylistRetry, redis.Z{
		Score:  float64(retryAt.Unix()),
		Member: string(raw),
	}).Err()
}

var claimGreylistScript = redis.NewScript(`
local items = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, tonumber(ARGV[2]))
if #items > 0 then
  redis.call('ZREM', KEYS[1], unpack(items))
end
return items
`)

// ClaimDueGreylistRetries atomically removes and returns due entries (score <= now) from zset:greylist_retry.
func (r *RedisStore) ClaimDueGreylistRetries(ctx context.Context, now time.Time, limit int) ([]GreylistEntry, error) {
	if limit <= 0 {
		limit = 50
	}
	res, err := claimGreylistScript.Run(ctx, r.client, []string{ZSetGreylistRetry}, now.Unix(), limit).StringSlice()
	if errors.Is(err, redis.Nil) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	entries := make([]GreylistEntry, 0, len(res))
	for _, raw := range res {
		var entry GreylistEntry
		if err := json.Unmarshal([]byte(raw), &entry); err == nil {
			entries = append(entries, entry)
		}
	}
	return entries, nil
}

// PushVerifyJob pushes a verification job onto stream:verify_jobs with SPEC.md flat fields.
func (r *RedisStore) PushVerifyJob(ctx context.Context, entry GreylistEntry) (string, error) {
	allowExt := "false"
	if entry.AllowExternalPlugin {
		allowExt = "true"
	}
	return r.client.XAdd(ctx, &redis.XAddArgs{
		Stream: StreamVerifyJobs,
		Values: map[string]any{
			"job_id":                entry.JobID,
			"workspace_id":          entry.WorkspaceID,
			"contact_id":            entry.ContactID,
			"email":                 strings.ToLower(strings.TrimSpace(entry.Email)),
			"allow_external_plugin": allowExt,
			"attempt":               strconv.Itoa(entry.Attempt),
		},
	}).Result()
}

// PushSendJob pushes a send job onto stream:send_jobs with SPEC.md flat fields.
func (r *RedisStore) PushSendJob(ctx context.Context, job SendJobMessage) (string, error) {
	isWarmup := "false"
	if job.IsWarmup {
		isWarmup = "true"
	}
	return r.client.XAdd(ctx, &redis.XAddArgs{
		Stream: StreamSendJobs,
		Values: map[string]any{
			"send_job_id":     job.SendJobID,
			"workspace_id":    job.WorkspaceID,
			"campaign_id":     job.CampaignID,
			"enrollment_id":   job.EnrollmentID,
			"mailbox_id":      job.MailboxID,
			"to_email":        job.ToEmail,
			"subject":         job.Subject,
			"body_text":       job.BodyText,
			"message_id":      job.MessageID,
			"in_reply_to":     job.InReplyTo,
			"references":      job.References,
			"unsubscribe_url": job.UnsubscribeURL,
			"is_warmup":       isWarmup,
		},
	}).Result()
}

// PushInboundEvent pushes an inbound email event onto stream:inbound_events with SPEC.md flat fields.
func (r *RedisStore) PushInboundEvent(ctx context.Context, ev InboundEvent) (string, error) {
	return r.client.XAdd(ctx, &redis.XAddArgs{
		Stream: StreamInboundEvents,
		Values: map[string]any{
			"workspace_id":   ev.WorkspaceID,
			"mailbox_id":     ev.MailboxID,
			"event_type":     ev.EventType,
			"from_email":     ev.FromEmail,
			"to_email":       ev.ToEmail,
			"subject":        ev.Subject,
			"body_text":      ev.BodyText,
			"rfc_message_id": ev.RFCMessageID,
			"in_reply_to":    ev.InReplyTo,
			"references":     ev.References,
			"bounce_code":    ev.BounceCode,
		},
	}).Result()
}

// RateLimitKey formats ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD> in UTC.
func RateLimitKey(mailboxID string, now time.Time) string {
	return fmt.Sprintf("%s%s:%s", RateLimitInboxPrefix, mailboxID, now.UTC().Format("2006-01-02"))
}

// GetMailboxDailySent returns the current counter for ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD>.
func (r *RedisStore) GetMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error) {
	val, err := r.client.Get(ctx, RateLimitKey(mailboxID, now)).Int64()
	if errors.Is(err, redis.Nil) {
		return 0, nil
	}
	return val, err
}

var incrRateLimitScript = redis.NewScript(`
local val = redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
return val
`)

// IncrMailboxDailySent atomically increments ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD> and sets EXPIRE 172800.
func (r *RedisStore) IncrMailboxDailySent(ctx context.Context, mailboxID string, now time.Time) (int64, error) {
	return incrRateLimitScript.Run(ctx, r.client, []string{RateLimitKey(mailboxID, now)}, int(RateLimitTTL.Seconds())).Int64()
}

// TenantRateLimitKey formats ratelimit:tenant:<workspace_id>:<tenant_key>:<YYYY-MM-DD> in UTC.
func TenantRateLimitKey(workspaceID, tenantKey string, now time.Time) string {
	return fmt.Sprintf("%s%s:%s:%s", RateLimitTenantPrefix, workspaceID, tenantKey, now.UTC().Format("2006-01-02"))
}

// GetTenantDailySent returns the current counter for ratelimit:tenant:<workspace_id>:<tenant_key>:<YYYY-MM-DD>.
func (r *RedisStore) GetTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	val, err := r.client.Get(ctx, TenantRateLimitKey(workspaceID, tenantKey, now)).Int64()
	if errors.Is(err, redis.Nil) {
		return 0, nil
	}
	return val, err
}

// IncrTenantDailySent atomically increments ratelimit:tenant:<workspace_id>:<tenant_key>:<YYYY-MM-DD> and sets EXPIRE 172800.
func (r *RedisStore) IncrTenantDailySent(ctx context.Context, workspaceID, tenantKey string, now time.Time) (int64, error) {
	return incrRateLimitScript.Run(ctx, r.client, []string{TenantRateLimitKey(workspaceID, tenantKey, now)}, int(RateLimitTTL.Seconds())).Int64()
}

// ClaimMailpitSeen atomically marks a Mailpit message ID as seen for a mailbox (returns true if newly claimed).
func (r *RedisStore) ClaimMailpitSeen(ctx context.Context, mailboxID, mailpitMsgID string) (bool, error) {
	key := fmt.Sprintf("mailpit:seen:%s:%s", mailboxID, mailpitMsgID)
	return r.client.SetNX(ctx, key, "1", 7*24*time.Hour).Result()
}
