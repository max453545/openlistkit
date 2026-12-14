package verifier

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

func randomCatchAllLocalPart() string {
	var b [6]byte
	if _, err := rand.Read(b[:]); err != nil {
		return fmt.Sprintf("olvk-catchall-%d", time.Now().UnixNano())
	}
	return "olvk-" + hex.EncodeToString(b[:])
}

// resolveCatchAll checks cache:catchall:<domain>; on cache miss, probes a random non-existent
// alias on mxHost and stores the result with a 7-day TTL (604800s).
func (e *Engine) resolveCatchAll(
	ctx context.Context,
	st Store,
	dialer Dialer,
	smtpPort int,
	domain string,
	mxHost string,
	mxProvider string,
) (isCatchAll bool, known bool) {
	if cached, err := st.GetCatchAllCache(ctx, domain); err == nil && cached != nil {
		return cached.IsCatchAll, true
	}

	probeEmail := randomCatchAllLocalPart() + "@" + domain
	release, err := e.MXLimiter.Acquire(ctx, mxHost)
	if err != nil {
		return false, false
	}
	probeRes := ProbeSMTP(ctx, dialer, mxHost, smtpPort, e.HeloDomain, e.ProbeFrom, []string{probeEmail})
	release()

	if probeRes.Err != nil || probeRes.SessionErr != 0 || len(probeRes.Recipients) == 0 {
		return false, false
	}

	code := probeRes.Recipients[0].Code
	if code >= 200 && code < 300 {
		_ = st.SetCatchAllCache(ctx, domain, store.CatchAllCacheEntry{
			IsCatchAll: true,
			MXProvider: mxProvider,
			CheckedAt:  time.Now().UTC().Format(time.RFC3339),
		})
		return true, true
	}
	if code >= 500 {
		_ = st.SetCatchAllCache(ctx, domain, store.CatchAllCacheEntry{
			IsCatchAll: false,
			MXProvider: mxProvider,
			CheckedAt:  time.Now().UTC().Format(time.RFC3339),
		})
		return false, true
	}
	return false, false
}
