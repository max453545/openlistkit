package warmup

import (
	"fmt"
	"hash/fnv"
	"strings"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// SelectPeerMailbox selects a peer warmup mailbox within the exact same workspace.
func SelectPeerMailbox(sender store.WarmupMailbox, pool []store.WarmupMailbox, offset int) (store.WarmupMailbox, bool) {
	candidates := make([]store.WarmupMailbox, 0, len(pool))
	for _, candidate := range pool {
		if candidate.Mailbox.WorkspaceID != sender.Mailbox.WorkspaceID {
			continue
		}
		if candidate.Mailbox.ID == sender.Mailbox.ID {
			continue
		}
		if candidate.Mailbox.Status != "active" {
			continue
		}
		candidates = append(candidates, candidate)
	}
	if len(candidates) == 0 {
		return store.WarmupMailbox{}, false
	}
	idx := offset % len(candidates)
	if idx < 0 {
		idx = -idx
	}
	return candidates[idx], true
}

// WarmupDailyBudget computes how many warmup sends remain today while sharing the
// ratelimit:inbox:<mailbox_id>:<YYYY-MM-DD> ceiling with campaign sends.
func WarmupDailyBudget(
	mailbox store.Mailbox,
	cfg store.WarmupConfig,
	redisSentToday int64,
	warmupSentToday int,
) int {
	dailyLimit := mailbox.DailyLimit
	if dailyLimit <= 0 {
		dailyLimit = 50
	}
	totalRemaining := dailyLimit - int(redisSentToday)
	if totalRemaining <= 0 {
		return 0
	}

	capLimit := cfg.CurrentDailyCap
	if capLimit <= 0 {
		capLimit = 5
	}
	warmupRemaining := capLimit - warmupSentToday
	if warmupRemaining <= 0 {
		return 0
	}
	if warmupRemaining < totalRemaining {
		return warmupRemaining
	}
	return totalRemaining
}

// ShouldAutoReply decides whether a peer receiving a warmup email should send a reply,
// stopping after one hop (when inReplyTo is non-empty) to avoid infinite reply loops.
func ShouldAutoReply(replyRatePercent int, inReplyTo string, seed string) bool {
	if strings.TrimSpace(inReplyTo) != "" {
		return false
	}
	if replyRatePercent <= 0 {
		return false
	}
	if replyRatePercent >= 100 {
		return true
	}
	h := fnv.New32a()
	_, _ = h.Write([]byte(seed))
	return int(h.Sum32()%100) < replyRatePercent
}

// BuildWarmupEmail generates a tagged warmup subject and body.
func BuildWarmupEmail(sender, peer store.WarmupMailbox, tag string, token string) (subject, body string) {
	if strings.TrimSpace(tag) == "" {
		tag = "OLK-WARMUP"
	}
	subject = fmt.Sprintf("[%s] {Quick sync|Project check-in|Notes from today} (%s)", tag, token)
	body = fmt.Sprintf(
		"{Hi|Hello|Hey} %s,\n\n{Hope your week is going well|Just checking in on our notes|Sharing a quick update on the schedule}.\n\nBest,\n%s\n\nRef: %s",
		firstDisplayName(peer.Mailbox),
		firstDisplayName(sender.Mailbox),
		tag,
	)
	return subject, body
}

func firstDisplayName(mb store.Mailbox) string {
	if strings.TrimSpace(mb.DisplayName) != "" {
		return strings.TrimSpace(mb.DisplayName)
	}
	parts := strings.SplitN(mb.Email, "@", 2)
	if len(parts) > 0 && parts[0] != "" {
		return parts[0]
	}
	return "team"
}
