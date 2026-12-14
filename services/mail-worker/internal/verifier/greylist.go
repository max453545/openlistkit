package verifier

import (
	"context"
	"log/slog"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

const MaxVerifyAttempts = 4

// GreylistDelay returns the exponential backoff duration for temporary 4xx deferrals:
// attempt 1 -> 60s, attempt 2 -> 300s, attempt 3 -> 900s, attempt >= 4 -> stop retrying.
func GreylistDelay(attempt int) (time.Duration, bool) {
	switch {
	case attempt <= 1:
		return 60 * time.Second, true
	case attempt == 2:
		return 300 * time.Second, true
	case attempt == 3:
		return 900 * time.Second, true
	default:
		return 0, false
	}
}

// IsGreylistCode returns true for SMTP 4xx temporary deferral codes (421, 450, 451, 452, etc.).
func IsGreylistCode(code int) bool {
	return code >= 400 && code < 500
}

// RunGreylistTicker periodically claims due entries from zset:greylist_retry and pushes them back to stream:verify_jobs.
func RunGreylistTicker(ctx context.Context, rdb *store.RedisStore, interval time.Duration, logger *slog.Logger) {
	if interval <= 0 {
		interval = 2 * time.Second
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			claimAndRequeueGreylist(ctx, rdb, time.Now().UTC(), logger)
		}
	}
}

func claimAndRequeueGreylist(ctx context.Context, rdb *store.RedisStore, now time.Time, logger *slog.Logger) {
	entries, err := rdb.ClaimDueGreylistRetries(ctx, now, 100)
	if err != nil {
		if ctx.Err() == nil && logger != nil {
			logger.Warn("greylist claim failed", "error", err)
		}
		return
	}
	for _, entry := range entries {
		if _, err := rdb.PushVerifyJob(ctx, entry); err != nil {
			if logger != nil {
				logger.Error("failed to re-enqueue greylist verify job", "email", entry.Email, "attempt", entry.Attempt, "error", err)
			}
			// Best-effort re-insert so the retry is not lost on transient Redis error.
			_ = rdb.EnqueueGreylistRetry(ctx, entry, now.Add(10*time.Second))
		}
	}
}
