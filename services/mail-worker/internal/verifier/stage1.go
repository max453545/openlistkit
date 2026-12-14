package verifier

import (
	"context"
	"net/mail"
	"regexp"
	"strings"
)

var (
	localPartRe   = regexp.MustCompile(`^[a-zA-Z0-9!#$%&'*+/=?^_` + "`" + `{|}~-]+(\.[a-zA-Z0-9!#$%&'*+/=?^_` + "`" + `{|}~-]+)*$`)
	domainLabelRe = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`)
)

// Stage1Result holds syntax, disposable, role, and domain auth check outcomes.
type Stage1Result struct {
	NormalizedEmail string
	LocalPart       string
	Domain          string
	SyntaxValid     bool
	IsDisposable    bool
	IsRoleBased     bool
	HasSPF          bool
	HasDMARC        bool
}

// ValidateSyntax validates and normalizes an email address according to RFC 5322/5321 rules.
func ValidateSyntax(raw string) (local, domain string, normalized string, ok bool) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" || len(trimmed) > 254 {
		return "", "", "", false
	}
	if strings.ContainsAny(trimmed, " \t\r\n<>\"(),;:\\[]") {
		return "", "", "", false
	}
	at := strings.LastIndexByte(trimmed, '@')
	if at <= 0 || at >= len(trimmed)-1 || strings.Count(trimmed, "@") != 1 {
		return "", "", "", false
	}

	parsed, err := mail.ParseAddress(trimmed)
	if err != nil || !strings.EqualFold(parsed.Address, trimmed) {
		return "", "", "", false
	}

	local = trimmed[:at]
	domain = strings.ToLower(trimmed[at+1:])

	if len(local) == 0 || len(local) > 64 || !localPartRe.MatchString(local) {
		return "", "", "", false
	}
	if !isValidDomain(domain) {
		return "", "", "", false
	}

	normalized = strings.ToLower(local) + "@" + domain
	return strings.ToLower(local), domain, normalized, true
}

func isValidDomain(domain string) bool {
	if len(domain) == 0 || len(domain) > 253 || strings.HasSuffix(domain, ".") {
		return false
	}
	labels := strings.Split(domain, ".")
	if len(labels) < 2 {
		return false
	}
	for _, lbl := range labels {
		if !domainLabelRe.MatchString(lbl) {
			return false
		}
	}
	tld := labels[len(labels)-1]
	if len(tld) < 2 {
		return false
	}
	allDigits := true
	for i := 0; i < len(tld); i++ {
		if tld[i] < '0' || tld[i] > '9' {
			allDigits = false
			break
		}
	}
	return !allDigits
}

// RunStage1 runs RFC 5322 syntax validation, disposable domain detection, role classification,
// and DNS SPF/DMARC checks.
func RunStage1(ctx context.Context, resolver DNSResolver, rawEmail string) Stage1Result {
	local, domain, norm, ok := ValidateSyntax(rawEmail)
	if !ok {
		return Stage1Result{
			NormalizedEmail: strings.ToLower(strings.TrimSpace(rawEmail)),
			SyntaxValid:     false,
		}
	}

	res := Stage1Result{
		NormalizedEmail: norm,
		LocalPart:       local,
		Domain:          domain,
		SyntaxValid:     true,
		IsDisposable:    IsDisposableDomain(domain),
		IsRoleBased:     IsRoleLocalPart(local),
	}

	if resolver != nil && !res.IsDisposable {
		res.HasSPF, res.HasDMARC = CheckSPFAndDMARC(ctx, resolver, domain)
	}
	return res
}

// CheckSPFAndDMARC inspects TXT records on domain (v=spf1) and _dmarc.domain (v=DMARC1).
func CheckSPFAndDMARC(ctx context.Context, resolver DNSResolver, domain string) (hasSPF, hasDMARC bool) {
	if txts, err := resolver.LookupTXT(ctx, domain); err == nil {
		for _, txt := range txts {
			if strings.HasPrefix(strings.ToLower(strings.TrimSpace(txt)), "v=spf1") {
				hasSPF = true
				break
			}
		}
	}
	if dmarcTxts, err := resolver.LookupTXT(ctx, "_dmarc."+domain); err == nil {
		for _, txt := range dmarcTxts {
			if strings.HasPrefix(strings.ToLower(strings.TrimSpace(txt)), "v=dmarc1") {
				hasDMARC = true
				break
			}
		}
	}
	return hasSPF, hasDMARC
}
