package imap

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
)

// MailpitAddress matches Mailpit's Address schema.
type MailpitAddress struct {
	Address string `json:"Address"`
	Name    string `json:"Name"`
}

// MailpitMessageSummary matches Mailpit's MessageSummary schema.
type MailpitMessageSummary struct {
	ID        string           `json:"ID"`
	MessageID string           `json:"MessageID"`
	From      MailpitAddress   `json:"From"`
	To        []MailpitAddress `json:"To"`
	Cc        []MailpitAddress `json:"Cc"`
	Subject   string           `json:"Subject"`
	Read      bool             `json:"Read"`
	Tags      []string         `json:"Tags"`
	Created   string           `json:"Created"`
}

// MailpitMessagesResponse matches Mailpit's GET /api/v1/messages response.
type MailpitMessagesResponse struct {
	Total    int                     `json:"total"`
	Count    int                     `json:"count"`
	Messages []MailpitMessageSummary `json:"messages"`
}

// MailpitClient polls Mailpit's HTTP API v1 for messages when provider == "mailpit".
type MailpitClient struct {
	BaseURL    string
	HTTPClient *http.Client
}

// NewMailpitClient constructs a MailpitClient normalizing MAILPIT_API_URL.
func NewMailpitClient(rawURL string) *MailpitClient {
	base := config.NormalizeMailpitBaseURL(rawURL)
	if base == "" {
		base = "http://localhost:8025"
	}
	return &MailpitClient{
		BaseURL:    base,
		HTTPClient: &http.Client{Timeout: 8 * time.Second},
	}
}

// ListMessages fetches recent message summaries from GET /api/v1/messages.
func (c *MailpitClient) ListMessages(ctx context.Context, limit int) ([]MailpitMessageSummary, error) {
	if limit <= 0 {
		limit = 50
	}
	endpoint := fmt.Sprintf("%s/api/v1/messages?limit=%d", c.BaseURL, limit)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return nil, err
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		return nil, fmt.Errorf("mailpit list messages HTTP %d", resp.StatusCode)
	}
	var parsed MailpitMessagesResponse
	if err := json.NewDecoder(resp.Body).Decode(&parsed); err != nil {
		return nil, err
	}
	return parsed.Messages, nil
}

// GetRawMessage downloads the raw RFC 5322 email source from GET /api/v1/message/{id}/raw.
func (c *MailpitClient) GetRawMessage(ctx context.Context, messageID string) ([]byte, error) {
	endpoint := fmt.Sprintf("%s/api/v1/message/%s/raw", c.BaseURL, url.PathEscape(messageID))
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return nil, err
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	if resp.StatusCode >= 400 {
		return nil, fmt.Errorf("mailpit get raw %s HTTP %d", messageID, resp.StatusCode)
	}
	return io.ReadAll(io.LimitReader(resp.Body, 4<<20))
}

// SummaryAddressesRecipient checks whether targetEmail is in To or Cc of msg.
func SummaryTargetsEmail(msg MailpitMessageSummary, targetEmail string) bool {
	want := strings.ToLower(strings.TrimSpace(targetEmail))
	if want == "" {
		return false
	}
	for _, a := range msg.To {
		if strings.EqualFold(strings.TrimSpace(a.Address), want) {
			return true
		}
	}
	for _, a := range msg.Cc {
		if strings.EqualFold(strings.TrimSpace(a.Address), want) {
			return true
		}
	}
	return false
}
