package sender

import (
	"hash/fnv"
	"math/rand"
	"regexp"
	"strings"
)

var innermostSpintaxRe = regexp.MustCompile(`\{([^{}]*\|[^{}]*)\}`)

// RenderSpintax resolves single-brace {option1|option2} spintax variants (supporting nesting)
// while leaving {{template_variables}} untouched. When seed is non-empty, selection is deterministic
// per seed (e.g. send_job_id); when seed is empty, selection uses a fresh pseudo-random source.
func RenderSpintax(input string, seed string) string {
	if !strings.Contains(input, "{") || !strings.Contains(input, "|") {
		return input
	}

	var rng *rand.Rand
	if seed != "" {
		h := fnv.New64a()
		_, _ = h.Write([]byte(seed))
		rng = rand.New(rand.NewSource(int64(h.Sum64())))
	}

	// Protect double-brace template markers if any slipped through unrendered.
	const openPlaceholder = "\x00OPEN2\x00"
	const closePlaceholder = "\x00CLOSE2\x00"
	current := strings.ReplaceAll(input, "{{", openPlaceholder)
	current = strings.ReplaceAll(current, "}}", closePlaceholder)

	for i := 0; i < 16; i++ {
		loc := innermostSpintaxRe.FindStringSubmatchIndex(current)
		if loc == nil {
			break
		}
		inner := current[loc[2]:loc[3]]
		options := strings.Split(inner, "|")
		var idx int
		if rng != nil {
			idx = rng.Intn(len(options))
		} else {
			idx = rand.Intn(len(options))
		}
		current = current[:loc[0]] + options[idx] + current[loc[1]:]
	}

	current = strings.ReplaceAll(current, openPlaceholder, "{{")
	current = strings.ReplaceAll(current, closePlaceholder, "}}")
	return current
}
