package warmup

import (
	"context"
	"strings"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/imap"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// RescueSpamForMailbox connects via IMAP to mb, rescues warmup-tagged threads from Spam/Junk
// into INBOX, and flags them \Flagged.
func RescueSpamForMailbox(
	ctx context.Context,
	vault *crypto.Vault,
	mb store.Mailbox,
	warmupTag string,
	insecureTLS bool,
) ([]imap.RescuedMessage, error) {
	if strings.TrimSpace(mb.IMAPHost) == "" || strings.EqualFold(mb.Provider, "mailpit") {
		return nil, nil
	}
	var creds crypto.MailboxCredentials
	if strings.TrimSpace(mb.EncryptedCredentials) != "" && vault != nil {
		var err error
		creds, err = vault.DecryptCredentials(mb.WorkspaceID, mb.EncryptedCredentials)
		if err != nil {
			return nil, err
		}
	}
	client, err := imap.DialAndAuth(ctx, mb, creds, insecureTLS, nil)
	if err != nil {
		return nil, err
	}
	defer func() {
		_ = client.Logout().Wait()
		_ = client.Close()
	}()

	return imap.RescueWarmupFromSpam(client, warmupTag)
}
