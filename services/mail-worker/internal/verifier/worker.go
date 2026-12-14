package verifier

import (
	"context"
	"log/slog"
	"net"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
	"github.com/redis/go-redis/v9"
)

// Store abstracts the Redis and Postgres persistence calls needed by the verification Engine.
type Store interface {
	GetCatchAllCache(ctx context.Context, domain string) (*store.CatchAllCacheEntry, error)
	SetCatchAllCache(ctx context.Context, domain string, entry store.CatchAllCacheEntry) error
	EnqueueGreylistRetry(ctx context.Context, entry store.GreylistEntry, retryAt time.Time) error
	SaveVerificationOutcome(ctx context.Context, rec store.VerificationRecord) error
	MarkJobRunning(ctx context.Context, workspaceID, jobID string) error
}

type combinedStore struct {
	pg  *store.PostgresStore
	rdb *store.RedisStore
}

func (c *combinedStore) GetCatchAllCache(ctx context.Context, domain string) (*store.CatchAllCacheEntry, error) {
	return c.rdb.GetCatchAllCache(ctx, domain)
}

func (c *combinedStore) SetCatchAllCache(ctx context.Context, domain string, entry store.CatchAllCacheEntry) error {
	return c.rdb.SetCatchAllCache(ctx, domain, entry)
}

func (c *combinedStore) EnqueueGreylistRetry(ctx context.Context, entry store.GreylistEntry, retryAt time.Time) error {
	return c.rdb.EnqueueGreylistRetry(ctx, entry, retryAt)
}

func (c *combinedStore) SaveVerificationOutcome(ctx context.Context, rec store.VerificationRecord) error {
	return c.pg.SaveVerificationOutcome(ctx, rec)
}

func (c *combinedStore) MarkJobRunning(ctx context.Context, workspaceID, jobID string) error {
	return c.pg.MarkJobRunning(ctx, workspaceID, jobID)
}

// NewCombinedStore wires PostgresStore and RedisStore into a verifier Store.
func NewCombinedStore(pg *store.PostgresStore, rdb *store.RedisStore) Store {
	return &combinedStore{pg: pg, rdb: rdb}
}

// VerifyJob represents an item consumed from stream:verify_jobs.
type VerifyJob struct {
	JobID               string
	WorkspaceID         string
	ContactID           string
	Email               string
	AllowExternalPlugin bool
	Attempt             int
}

// VerifyOutcome summarizes the verification result (or greylist deferral).
type VerifyOutcome struct {
	Deferred bool
	Record   store.VerificationRecord
}

// Engine executes the 3-stage email verification pipeline.
type Engine struct {
	Store          Store
	Resolver       DNSResolver
	Dialer         Dialer
	MXLimiter      *MXLimiter
	ExternalPlugin ExternalCatchAllPlugin
	Metrics        *health.Metrics
	HeloDomain     string
	ProbeFrom      string
	SMTPPort       int
	Timeout        time.Duration
	Mode           string // "live" or "sandbox"
	Logger         *slog.Logger
}

// NewEngine builds an Engine from runtime configuration.
func NewEngine(cfg *config.Config, st Store, metrics *health.Metrics, logger *slog.Logger) (*Engine, error) {
	dialer, err := BuildDialer(cfg.SMTPVerifyProxyURL, cfg.SMTPVerifyTimeout)
	if err != nil {
		return nil, err
	}
	return &Engine{
		Store:          st,
		Resolver:       NetResolver{},
		Dialer:         dialer,
		MXLimiter:      NewMXLimiter(cfg.SMTPVerifyPerMXLimit),
		ExternalPlugin: NewExternalCatchAllPlugin(cfg.ExternalCatchAllProvider, cfg.ExternalCatchAllAPIKey, cfg.ExternalCatchAllBaseURL),
		Metrics:        metrics,
		HeloDomain:     cfg.SMTPHeloDomain,
		ProbeFrom:      cfg.SMTPProbeFrom,
		SMTPPort:       cfg.SMTPVerifyPort,
		Timeout:        cfg.SMTPVerifyTimeout,
		Mode:           cfg.SMTPVerifyMode,
		Logger:         logger,
	}, nil
}

// Verify runs Stage 1 -> Stage 2 -> Stage 3 for a single VerifyJob.
func (e *Engine) Verify(ctx context.Context, job VerifyJob) (VerifyOutcome, error) {
	attempt := job.Attempt
	if attempt <= 0 {
		attempt = 1
	}
	timeout := e.Timeout
	if timeout <= 0 {
		timeout = 4 * time.Second
	}
	smtpPort := e.SMTPPort
	if smtpPort <= 0 {
		smtpPort = 25
	}
	resolver := e.Resolver
	if resolver == nil {
		resolver = NetResolver{}
	}
	dialer := e.Dialer
	if dialer == nil {
		dialer = &net.Dialer{Timeout: timeout}
	}

	now := time.Now().UTC()
	rec := store.VerificationRecord{
		WorkspaceID: job.WorkspaceID,
		ContactID:   job.ContactID,
		JobID:       job.JobID,
		Email:       strings.ToLower(strings.TrimSpace(job.Email)),
		MXRecords:   []string{},
		MXProvider:  "none",
		CheckedAt:   now,
	}

	// Stage 1: RFC 5322 syntax, disposable domain, role account, SPF/DMARC.
	s1Ctx, s1Cancel := context.WithTimeout(ctx, timeout)
	s1 := RunStage1(s1Ctx, resolver, job.Email)
	s1Cancel()

	rec.Email = s1.NormalizedEmail
	rec.Domain = s1.Domain
	rec.IsDisposable = s1.IsDisposable
	rec.IsRoleBased = s1.IsRoleBased

	if !s1.SyntaxValid {
		rec.Status = "invalid"
		rec.SubStatus = "bad_syntax"
		rec.Score = 0
		return e.finalize(ctx, rec)
	}
	if s1.IsDisposable {
		rec.Status = "invalid"
		rec.SubStatus = "disposable"
		rec.Score = 5
		return e.finalize(ctx, rec)
	}

	// Stage 2a: DNS MX lookup + mx_provider fingerprinting.
	mxCtx, mxCancel := context.WithTimeout(ctx, timeout)
	mxRes, _ := ResolveMX(mxCtx, resolver, s1.Domain)
	mxCancel()

	rec.MXRecords = mxRes.Hosts
	rec.MXProvider = mxRes.MXProvider
	if len(mxRes.Hosts) == 0 {
		rec.Status = "invalid"
		rec.SubStatus = "no_mx"
		rec.Score = 0
		return e.finalize(ctx, rec)
	}

	// Optional sandbox mode skips live outbound port-25 probing after DNS MX validation.
	if strings.EqualFold(e.Mode, "sandbox") {
		cached, _ := e.Store.GetCatchAllCache(ctx, s1.Domain)
		if cached == nil {
			_ = e.Store.SetCatchAllCache(ctx, s1.Domain, store.CatchAllCacheEntry{
				IsCatchAll: false,
				MXProvider: mxRes.MXProvider,
				CheckedAt:  now.Format(time.RFC3339),
			})
		} else if cached.IsCatchAll {
			rec.IsCatchAll = true
			rec.Status = "catch_all"
			rec.SubStatus = "catch_all_domain"
			rec.Score = 65
			return e.finalize(ctx, rec)
		}
		if s1.IsRoleBased {
			rec.Status = "risky"
			rec.SubStatus = "role_account"
			rec.Score = 70
		} else {
			rec.Status = "valid"
			rec.SubStatus = "sandbox_mock"
			rec.Score = 90
		}
		return e.finalize(ctx, rec)
	}

	// Stage 2b: SMTP probe across up to 2 highest-priority MX hosts.
	maxMX := len(mxRes.Hosts)
	if maxMX > 2 {
		maxMX = 2
	}

	var lastErr error
	var lastBanner string
	var lastSessionCode int

	for i := 0; i < maxMX; i++ {
		mxHost := mxRes.Hosts[i]
		release, err := e.MXLimiter.Acquire(ctx, mxHost)
		if err != nil {
			return VerifyOutcome{}, err
		}

		probeCtx, probeCancel := context.WithTimeout(ctx, timeout)
		probeRes := ProbeSMTP(probeCtx, dialer, mxHost, smtpPort, e.HeloDomain, e.ProbeFrom, []string{s1.NormalizedEmail})
		probeCancel()
		release()

		if probeRes.Banner != "" {
			lastBanner = probeRes.Banner
		}

		// Handle greylisting on banner/EHLO/MAIL FROM.
		if probeRes.SessionErr != 0 {
			lastSessionCode = probeRes.SessionErr
			if IsGreylistCode(probeRes.SessionErr) {
				return e.handleGreylist(ctx, job, attempt, rec, probeRes.SessionErr, lastBanner)
			}
			continue
		}
		if probeRes.Err != nil || len(probeRes.Recipients) == 0 {
			lastErr = probeRes.Err
			continue
		}

		rcpt := probeRes.Recipients[0]
		rec.SMTPCode = rcpt.Code
		rec.SMTPBanner = probeRes.Banner

		// 4xx deferral -> exponential greylist backoff.
		if IsGreylistCode(rcpt.Code) {
			return e.handleGreylist(ctx, job, attempt, rec, rcpt.Code, probeRes.Banner)
		}

		// 5xx hard rejection -> invalid (and cache non-catchall).
		if rcpt.Code >= 500 {
			if cached, _ := e.Store.GetCatchAllCache(ctx, s1.Domain); cached == nil {
				_ = e.Store.SetCatchAllCache(ctx, s1.Domain, store.CatchAllCacheEntry{
					IsCatchAll: false,
					MXProvider: mxRes.MXProvider,
					CheckedAt:  now.Format(time.RFC3339),
				})
			}
			rec.Status = "invalid"
			rec.SubStatus = "smtp_550"
			rec.Score = 5
			return e.finalize(ctx, rec)
		}

		// 2xx accepted -> run Stage 3 catch-all check (+ optional external plugin).
		if rcpt.Code >= 200 && rcpt.Code < 300 {
			caCtx, caCancel := context.WithTimeout(ctx, timeout)
			isCatchAll, _ := e.resolveCatchAll(caCtx, e.Store, dialer, smtpPort, s1.Domain, mxHost, mxRes.MXProvider)
			caCancel()

			rec.IsCatchAll = isCatchAll
			if isCatchAll {
				if job.AllowExternalPlugin && e.ExternalPlugin != nil {
					extCtx, extCancel := context.WithTimeout(ctx, 10*time.Second)
					extOut, extErr := e.ExternalPlugin.Verify(extCtx, s1.NormalizedEmail)
					extCancel()
					if extErr == nil && extOut.Status != "" && extOut.Status != "unknown" {
						rec.ExternalPluginUsed = true
						rec.Status = extOut.Status
						rec.Score = extOut.Score
						switch extOut.Status {
						case "valid":
							rec.SubStatus = "smtp_250"
						case "invalid":
							rec.SubStatus = "smtp_550"
						case "catch_all":
							rec.SubStatus = "catch_all_domain"
						default:
							rec.SubStatus = "catch_all_domain"
						}
						return e.finalize(ctx, rec)
					}
				}
				rec.Status = "catch_all"
				rec.SubStatus = "catch_all_domain"
				rec.Score = 65
				return e.finalize(ctx, rec)
			}

			if s1.IsRoleBased {
				rec.Status = "risky"
				rec.SubStatus = "role_account"
				rec.Score = 70
				return e.finalize(ctx, rec)
			}

			rec.Status = "valid"
			rec.SubStatus = "smtp_250"
			rec.Score = 95
			return e.finalize(ctx, rec)
		}
	}

	// All MX hosts timed out or failed without definitive SMTP status.
	rec.SMTPBanner = lastBanner
	if lastSessionCode >= 500 {
		rec.SMTPCode = lastSessionCode
		rec.Status = "unknown"
		rec.SubStatus = "timeout"
		rec.Score = 30
	} else {
		_ = lastErr
		rec.Status = "unknown"
		rec.SubStatus = "timeout"
		rec.Score = 30
	}
	return e.finalize(ctx, rec)
}

func (e *Engine) handleGreylist(
	ctx context.Context,
	job VerifyJob,
	attempt int,
	rec store.VerificationRecord,
	smtpCode int,
	banner string,
) (VerifyOutcome, error) {
	if delay, shouldRetry := GreylistDelay(attempt); shouldRetry {
		nextAttempt := attempt + 1
		retryAt := time.Now().UTC().Add(delay)
		entry := store.GreylistEntry{
			JobID:               job.JobID,
			WorkspaceID:         job.WorkspaceID,
			ContactID:           job.ContactID,
			Email:               rec.Email,
			AllowExternalPlugin: job.AllowExternalPlugin,
			Attempt:             nextAttempt,
		}
		if err := e.Store.EnqueueGreylistRetry(ctx, entry, retryAt); err != nil {
			return VerifyOutcome{}, err
		}
		if job.JobID != "" {
			_ = e.Store.MarkJobRunning(ctx, job.WorkspaceID, job.JobID)
		}
		if e.Metrics != nil {
			e.Metrics.GreylistRetries.Add(1)
		}
		return VerifyOutcome{Deferred: true, Record: rec}, nil
	}

	rec.SMTPCode = smtpCode
	rec.SMTPBanner = banner
	rec.Status = "unknown"
	rec.SubStatus = "greylisted"
	rec.Score = 40
	return e.finalize(ctx, rec)
}

func (e *Engine) finalize(ctx context.Context, rec store.VerificationRecord) (VerifyOutcome, error) {
	if err := e.Store.SaveVerificationOutcome(ctx, rec); err != nil {
		return VerifyOutcome{}, err
	}
	if e.Metrics != nil {
		e.Metrics.RecordVerification(rec.Status)
	}
	return VerifyOutcome{Deferred: false, Record: rec}, nil
}

// RunConsumer consumes stream:verify_jobs via consumer group verify-workers.
func RunConsumer(ctx context.Context, rdb *store.RedisStore, engine *Engine, concurrency int, logger *slog.Logger) error {
	if err := rdb.EnsureConsumerGroup(ctx, store.StreamVerifyJobs, store.VerifyConsumerGroup); err != nil {
		return err
	}
	if concurrency <= 0 {
		concurrency = 8
	}

	hostname, _ := os.Hostname()
	consumerName := hostname + "-verify-" + strconv.Itoa(os.Getpid())

	msgCh := make(chan redis.XMessage, concurrency*2)
	var wg sync.WaitGroup
	for i := 0; i < concurrency; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for msg := range msgCh {
				job := parseVerifyStreamMessage(msg)
				if job.WorkspaceID == "" || job.Email == "" {
					_ = rdb.Client().XAck(ctx, store.StreamVerifyJobs, store.VerifyConsumerGroup, msg.ID).Err()
					continue
				}
				if _, err := engine.Verify(ctx, job); err != nil {
					if logger != nil {
						logger.Error("verify job failed", "stream_id", msg.ID, "email", job.Email, "error", err)
					}
					continue
				}
				if err := rdb.Client().XAck(ctx, store.StreamVerifyJobs, store.VerifyConsumerGroup, msg.ID).Err(); err != nil && logger != nil {
					logger.Warn("xack verify job failed", "stream_id", msg.ID, "error", err)
				}
			}
		}()
	}

	defer func() {
		close(msgCh)
		wg.Wait()
	}()

	// First reclaim any pending messages left idle by crashed workers.
	reclaimPendingVerify(ctx, rdb, consumerName, msgCh, logger)

	lastReclaim := time.Now()
	for {
		if ctx.Err() != nil {
			return nil
		}
		if time.Since(lastReclaim) > 30*time.Second {
			reclaimPendingVerify(ctx, rdb, consumerName, msgCh, logger)
			lastReclaim = time.Now()
		}

		streams, err := rdb.Client().XReadGroup(ctx, &redis.XReadGroupArgs{
			Group:    store.VerifyConsumerGroup,
			Consumer: consumerName,
			Streams:  []string{store.StreamVerifyJobs, ">"},
			Count:    int64(concurrency),
			Block:    2 * time.Second,
		}).Result()
		if err != nil {
			if err == redis.Nil || ctx.Err() != nil {
				continue
			}
			if strings.Contains(err.Error(), "NOGROUP") {
				_ = rdb.EnsureConsumerGroup(ctx, store.StreamVerifyJobs, store.VerifyConsumerGroup)
			}
			if logger != nil {
				logger.Warn("xreadgroup verify_jobs error", "error", err)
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

func reclaimPendingVerify(ctx context.Context, rdb *store.RedisStore, consumerName string, msgCh chan<- redis.XMessage, logger *slog.Logger) {
	msgs, _, err := rdb.Client().XAutoClaim(ctx, &redis.XAutoClaimArgs{
		Stream:   store.StreamVerifyJobs,
		Group:    store.VerifyConsumerGroup,
		Consumer: consumerName,
		MinIdle:  60 * time.Second,
		Start:    "0-0",
		Count:    20,
	}).Result()
	if err != nil {
		if logger != nil && ctx.Err() == nil {
			logger.Debug("xautoclaim verify_jobs skipped", "error", err)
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

func parseVerifyStreamMessage(msg redis.XMessage) VerifyJob {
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

	attempt := 1
	if raw := get("attempt"); raw != "" {
		if parsed, err := strconv.Atoi(raw); err == nil && parsed > 0 {
			attempt = parsed
		}
	}
	allowExt, _ := strconv.ParseBool(get("allow_external_plugin"))

	return VerifyJob{
		JobID:               get("job_id"),
		WorkspaceID:         get("workspace_id"),
		ContactID:           get("contact_id"),
		Email:               strings.ToLower(get("email")),
		AllowExternalPlugin: allowExt,
		Attempt:             attempt,
	}
}
