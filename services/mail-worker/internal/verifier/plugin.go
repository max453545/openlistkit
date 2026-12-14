package verifier

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// ExternalVerifyOutcome represents the verdict returned by an external catch-all verification plugin.
type ExternalVerifyOutcome struct {
	Status string // "valid", "invalid", "catch_all", "risky", "unknown"
	Score  int
	Detail string
}

// ExternalCatchAllPlugin defines a pluggable HTTP verifier (e.g., BounceBan, Scrubby, MillionVerifier)
// invoked in Stage 3 when a domain is catch-all and allow_external_plugin=true.
type ExternalCatchAllPlugin interface {
	Name() string
	Verify(ctx context.Context, email string) (ExternalVerifyOutcome, error)
}

// HTTPCatchAllPlugin supports BounceBan, Scrubby, and MillionVerifier REST APIs.
type HTTPCatchAllPlugin struct {
	Provider   string // "bounceban", "scrubby", "millionverifier"
	APIKey     string
	BaseURL    string
	HTTPClient *http.Client
}

// NewExternalCatchAllPlugin constructs an ExternalCatchAllPlugin when provider and APIKey are configured.
func NewExternalCatchAllPlugin(provider, apiKey, baseURL string) ExternalCatchAllPlugin {
	p := strings.ToLower(strings.TrimSpace(provider))
	k := strings.TrimSpace(apiKey)
	if p == "" || k == "" {
		return nil
	}
	b := strings.TrimRight(strings.TrimSpace(baseURL), "/")
	if b == "" {
		switch p {
		case "bounceban":
			b = "https://api.bounceban.com"
		case "scrubby":
			b = "https://api.scrubby.io"
		case "millionverifier":
			b = "https://api.millionverifier.com"
		default:
			return nil
		}
	}
	return &HTTPCatchAllPlugin{
		Provider:   p,
		APIKey:     k,
		BaseURL:    b,
		HTTPClient: &http.Client{Timeout: 10 * time.Second},
	}
}

func (p *HTTPCatchAllPlugin) Name() string { return p.Provider }

func (p *HTTPCatchAllPlugin) Verify(ctx context.Context, email string) (ExternalVerifyOutcome, error) {
	client := p.HTTPClient
	if client == nil {
		client = &http.Client{Timeout: 10 * time.Second}
	}

	var endpoint string
	switch p.Provider {
	case "bounceban":
		endpoint = fmt.Sprintf("%s/v1/verify/single?email=%s", p.BaseURL, url.QueryEscape(email))
	case "scrubby":
		endpoint = fmt.Sprintf("%s/verify?email=%s", p.BaseURL, url.QueryEscape(email))
	case "millionverifier":
		endpoint = fmt.Sprintf("%s/api/v3/?api=%s&email=%s", p.BaseURL, url.QueryEscape(p.APIKey), url.QueryEscape(email))
	default:
		return ExternalVerifyOutcome{Status: "unknown"}, fmt.Errorf("unsupported external catch-all provider %q", p.Provider)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return ExternalVerifyOutcome{}, err
	}
	req.Header.Set("Accept", "application/json")
	if p.Provider == "bounceban" || p.Provider == "scrubby" {
		req.Header.Set("Authorization", p.APIKey)
	}

	resp, err := client.Do(req)
	if err != nil {
		return ExternalVerifyOutcome{}, err
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		return ExternalVerifyOutcome{Status: "unknown"}, fmt.Errorf("%s returned HTTP %d", p.Provider, resp.StatusCode)
	}

	var payload map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&payload); err != nil {
		return ExternalVerifyOutcome{}, err
	}

	rawResult := strings.ToLower(firstStringField(payload, "result", "status", "verdict"))
	switch rawResult {
	case "deliverable", "valid", "ok":
		return ExternalVerifyOutcome{Status: "valid", Score: 92, Detail: rawResult}, nil
	case "undeliverable", "invalid", "bad":
		return ExternalVerifyOutcome{Status: "invalid", Score: 5, Detail: rawResult}, nil
	case "catch_all", "accept_all", "catchall":
		return ExternalVerifyOutcome{Status: "catch_all", Score: 65, Detail: rawResult}, nil
	case "risky":
		return ExternalVerifyOutcome{Status: "risky", Score: 60, Detail: rawResult}, nil
	default:
		return ExternalVerifyOutcome{Status: "unknown", Score: 50, Detail: rawResult}, nil
	}
}

func firstStringField(m map[string]any, keys ...string) string {
	for _, k := range keys {
		if v, ok := m[k]; ok {
			if s, ok := v.(string); ok && s != "" {
				return s
			}
		}
	}
	return ""
}
