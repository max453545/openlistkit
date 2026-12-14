package sender

import (
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// WeekdaysElapsed counts whole UTC weekdays (Mon-Fri) between createdAt and now.
func WeekdaysElapsed(createdAt, now time.Time) int {
	if createdAt.IsZero() || now.Before(createdAt) {
		return 0
	}
	start := time.Date(createdAt.UTC().Year(), createdAt.UTC().Month(), createdAt.UTC().Day(), 0, 0, 0, 0, time.UTC)
	end := time.Date(now.UTC().Year(), now.UTC().Month(), now.UTC().Day(), 0, 0, 0, 0, time.UTC)
	if !end.After(start) {
		return 0
	}
	count := 0
	for d := start.AddDate(0, 0, 1); !d.After(end); d = d.AddDate(0, 0, 1) {
		wd := d.Weekday()
		if wd != time.Saturday && wd != time.Sunday {
			count++
		}
	}
	return count
}

// RampUpDailyCeiling computes the progressive weekday ramp-up ceiling:
// 0 -> 1, 1 -> 5, 2 -> 9, 3 -> 13, 4 -> 17, 5 -> 21, 6+ -> 25/day.
func RampUpDailyCeiling(weekdaysElapsed int) int {
	if weekdaysElapsed <= 0 {
		return 1
	}
	ceiling := 1 + weekdaysElapsed*4
	if ceiling > 25 {
		return 25
	}
	return ceiling
}

// EffectiveDailyLimit resolves the active daily sending limit for a mailbox,
// enforcing mailboxes.daily_limit, optional weekday ramp-up ceiling, and warmup daily cap.
func EffectiveDailyLimit(
	mailbox store.Mailbox,
	warmupCfg *store.WarmupConfig,
	enforceRampup bool,
	isWarmup bool,
	now time.Time,
) int {
	limit := mailbox.DailyLimit
	if limit <= 0 {
		limit = 50
	}
	if enforceRampup {
		ramp := RampUpDailyCeiling(WeekdaysElapsed(mailbox.CreatedAt, now))
		if ramp < limit {
			limit = ramp
		}
	}
	if isWarmup && warmupCfg != nil && warmupCfg.CurrentDailyCap > 0 {
		if warmupCfg.CurrentDailyCap < limit {
			limit = warmupCfg.CurrentDailyCap
		}
	}
	return limit
}
