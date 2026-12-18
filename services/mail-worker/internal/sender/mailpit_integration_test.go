package sender

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/imap"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

func TestMailpitSMTPDeliveryAndHTTPReadback(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	mpClient := imap.NewMailpitClient("http://localhost:8025")
	if _, err := mpClient.ListMessages(ctx, 1); err != nil {
		t.Skip("mailpit unreachable:", err)
	}

	vault, err := crypto.NewVaultFromHex("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
	if err != nil {
		t.Fatalf("NewVaultFromHex: %v", err)
	}

	wsID := "550e8400-e29b-41d4-a716-446655440000"
	mbID := "550e8400-e29b-41d4-a716-446655440077"
	encCreds, _ := vault.EncryptCredentials(wsID, crypto.MailboxCredentials{
		Username: "go-worker-test@openlistkit.local",
		Password: "non-empty-mailpit-password",
	})

	st := newMemSenderStore()
	st.mailboxes[mbID] = store.Mailbox{
		ID:                   mbID,
		WorkspaceID:          wsID,
		Email:                "go-worker-test@openlistkit.local",
		DisplayName:          "Go Worker Test",
		Provider:             "mailpit",
		SMTPHost:             "localhost",
		SMTPPort:             1025,
		SMTPUseTLS:           false,
		EncryptedCredentials: encCreds,
		DailyLimit:           50,
		Status:               "active",
		CreatedAt:            time.Now().UTC(),
	}

	eng := &Engine{
		Store:     st,
		Vault:     vault,
		Transport: &NetSMTPTransport{DefaultHost: "localhost", DefaultPort: 1025, HeloDomain: "openlistkit.local", Timeout: 5 * time.Second},
		Metrics:   &health.Metrics{},
	}

	uniqueID := uuid.NewString()[:8]
	toEmail := "mailpit-check-" + uniqueID + "@example.test"
	msgID := "<mp-test-" + uniqueID + "@openlistkit.local>"

	status, err := eng.ProcessSendJob(ctx, store.SendJobMessage{
		SendJobID:      uuid.NewString(),
		WorkspaceID:    wsID,
		MailboxID:      mbID,
		ToEmail:        toEmail,
		Subject:        "Mailpit Smoke " + uniqueID,
		BodyText:       "Hello from Go mail-worker!",
		MessageID:      msgID,
		UnsubscribeURL: "http://localhost:8000/api/v1/unsubscribe/test-" + uniqueID,
	})
	if err != nil || status != "sent" {
		t.Fatalf("ProcessSendJob via Mailpit: status=%q err=%v", status, err)
	}

	msgs, err := mpClient.ListMessages(ctx, 20)
	if err != nil {
		t.Fatalf("Mailpit ListMessages: %v", err)
	}
	var foundID string
	for _, m := range msgs {
		if imap.SummaryTargetsEmail(m, toEmail) {
			foundID = m.ID
			break
		}
	}
	if foundID == "" {
		t.Fatalf("sent message to %s not found in Mailpit", toEmail)
	}

	t.Cleanup(func() {
		delBody, _ := json.Marshal(map[string][]string{"IDs": {foundID}})
		req, _ := http.NewRequest(http.MethodDelete, "http://localhost:8025/api/v1/messages", bytes.NewReader(delBody))
		req.Header.Set("Content-Type", "application/json")
		_, _ = http.DefaultClient.Do(req)
	})

	raw, err := mpClient.GetRawMessage(ctx, foundID)
	if err != nil {
		t.Fatalf("GetRawMessage: %v", err)
	}
	rawStr := string(raw)
	if !strings.Contains(rawStr, "List-Unsubscribe: <http://localhost:8000/api/v1/unsubscribe/test-"+uniqueID+">") {
		t.Fatalf("missing List-Unsubscribe header in Mailpit raw:\n%s", rawStr)
	}
	if !strings.Contains(rawStr, "List-Unsubscribe-Post: List-Unsubscribe=One-Click") {
		t.Fatalf("missing List-Unsubscribe-Post header in Mailpit raw:\n%s", rawStr)
	}
}
