package imap

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"net"
	"strconv"
	"strings"
	"time"

	"github.com/emersion/go-imap/v2"
	"github.com/emersion/go-imap/v2/imapclient"
	"github.com/emersion/go-sasl"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// FetchedMessage represents a raw message fetched from an IMAP mailbox.
type FetchedMessage struct {
	UID imap.UID
	Raw []byte
}

// RescuedMessage describes a warmup thread rescued from a spam/junk folder into INBOX.
type RescuedMessage struct {
	UID          imap.UID
	Folder       string
	RFCMessageID string
	FromEmail    string
	Subject      string
}

type xoauth2SASL struct {
	username string
	token    string
}

func (x *xoauth2SASL) Start() (mech string, ir []byte, err error) {
	ir = []byte(fmt.Sprintf("user=%s\x01auth=Bearer %s\x01\x01", x.username, x.token))
	return "XOAUTH2", ir, nil
}

func (x *xoauth2SASL) Next(challenge []byte) (response []byte, err error) {
	if len(challenge) > 0 {
		return nil, fmt.Errorf("xoauth2 challenge rejected: %s", string(challenge))
	}
	return nil, nil
}

var _ sasl.Client = (*xoauth2SASL)(nil)

// DialAndAuth connects to an IMAP server and authenticates using LOGIN or XOAUTH2.
func DialAndAuth(
	ctx context.Context,
	mailbox store.Mailbox,
	creds crypto.MailboxCredentials,
	insecureSkipVerify bool,
	onMailboxUpdate func(),
) (*imapclient.Client, error) {
	host := strings.TrimSpace(mailbox.IMAPHost)
	if host == "" {
		return nil, errors.New("imap_host is empty")
	}
	port := mailbox.IMAPPort
	if port <= 0 {
		if mailbox.IMAPUseTLS {
			port = 993
		} else {
			port = 143
		}
	}
	addr := net.JoinHostPort(host, strconv.Itoa(port))

	tlsCfg := &tls.Config{
		ServerName:         host,
		InsecureSkipVerify: insecureSkipVerify,
	}
	opts := &imapclient.Options{
		TLSConfig: tlsCfg,
	}
	if onMailboxUpdate != nil {
		opts.UnilateralDataHandler = &imapclient.UnilateralDataHandler{
			Mailbox: func(_ *imapclient.UnilateralDataMailbox) {
				onMailboxUpdate()
			},
		}
	}

	netDialer := &net.Dialer{Timeout: 15 * time.Second}
	var client *imapclient.Client
	var err error
	if mailbox.IMAPUseTLS {
		if port == 993 {
			conn, dialErr := (&tls.Dialer{NetDialer: netDialer, Config: tlsCfg}).DialContext(ctx, "tcp", addr)
			if dialErr != nil {
				return nil, fmt.Errorf("imap tls dial %s: %w", addr, dialErr)
			}
			client = imapclient.New(conn, opts)
			err = client.WaitGreeting()
		} else {
			client, err = imapclient.DialStartTLS(addr, opts)
		}
	} else {
		conn, dialErr := netDialer.DialContext(ctx, "tcp", addr)
		if dialErr != nil {
			return nil, fmt.Errorf("imap dial %s: %w", addr, dialErr)
		}
		client = imapclient.New(conn, opts)
		err = client.WaitGreeting()
	}
	if err != nil {
		if client != nil {
			_ = client.Close()
		}
		return nil, fmt.Errorf("imap connect %s: %w", addr, err)
	}

	username := strings.TrimSpace(creds.Username)
	if username == "" {
		username = strings.TrimSpace(mailbox.Email)
	}

	if strings.TrimSpace(creds.AccessToken) != "" {
		if err := client.Authenticate(&xoauth2SASL{
			username: username,
			token:    strings.TrimSpace(creds.AccessToken),
		}); err != nil {
			_ = client.Close()
			return nil, fmt.Errorf("imap xoauth2 auth: %w", err)
		}
		return client, nil
	}

	if err := client.Login(username, creds.Password).Wait(); err != nil {
		_ = client.Close()
		return nil, fmt.Errorf("imap login: %w", err)
	}
	return client, nil
}

// FetchUnseenMessages selects folder, searches UNSEEN messages, and fetches their full RFC822 content.
func FetchUnseenMessages(client *imapclient.Client, folder string) ([]FetchedMessage, error) {
	if folder == "" {
		folder = "INBOX"
	}
	if _, err := client.Select(folder, nil).Wait(); err != nil {
		return nil, fmt.Errorf("select %s: %w", folder, err)
	}

	searchRes, err := client.UIDSearch(&imap.SearchCriteria{
		NotFlag: []imap.Flag{imap.FlagSeen},
	}, nil).Wait()
	if err != nil {
		return nil, fmt.Errorf("uid search unseen: %w", err)
	}

	uids := searchRes.AllUIDs()
	if len(uids) == 0 {
		return nil, nil
	}
	if len(uids) > 50 {
		uids = uids[len(uids)-50:]
	}

	var uidSet imap.UIDSet
	for _, uid := range uids {
		uidSet.AddNum(uid)
	}

	bodyItem := &imap.FetchItemBodySection{Peek: true}
	msgs, err := client.Fetch(uidSet, &imap.FetchOptions{
		UID:         true,
		BodySection: []*imap.FetchItemBodySection{bodyItem},
	}).Collect()
	if err != nil {
		return nil, fmt.Errorf("fetch messages: %w", err)
	}

	out := make([]FetchedMessage, 0, len(msgs))
	for _, m := range msgs {
		raw := m.FindBodySection(bodyItem)
		if len(raw) == 0 {
			continue
		}
		out = append(out, FetchedMessage{
			UID: m.UID,
			Raw: raw,
		})
	}
	return out, nil
}

// MarkSeen marks the given UIDs as \Seen in the currently selected mailbox.
func MarkSeen(client *imapclient.Client, uids []imap.UID) error {
	if len(uids) == 0 {
		return nil
	}
	var uidSet imap.UIDSet
	for _, u := range uids {
		uidSet.AddNum(u)
	}
	return client.Store(uidSet, &imap.StoreFlags{
		Op:     imap.StoreFlagsAdd,
		Silent: true,
		Flags:  []imap.Flag{imap.FlagSeen},
	}, nil).Close()
}

// RescueWarmupFromSpam scans spam/junk folders for warmup-tagged emails, flags them \Flagged,
// and moves them to INBOX.
func RescueWarmupFromSpam(client *imapclient.Client, warmupTag string) ([]RescuedMessage, error) {
	if warmupTag == "" {
		warmupTag = "OLK-WARMUP"
	}

	boxes, err := client.List("", "*", nil).Collect()
	if err != nil {
		return nil, fmt.Errorf("imap list folders: %w", err)
	}

	spamFolders := findSpamFolders(boxes)
	if len(spamFolders) == 0 {
		return nil, nil
	}

	caps := client.Caps()
	hasMove := caps.Has(imap.CapMove)

	var rescued []RescuedMessage
	for _, folder := range spamFolders {
		if _, err := client.Select(folder, nil).Wait(); err != nil {
			continue
		}

		// Search all messages in spam folder (capped at latest 50) and inspect for warmupTag.
		searchRes, err := client.UIDSearch(&imap.SearchCriteria{}, nil).Wait()
		if err != nil {
			continue
		}
		uids := searchRes.AllUIDs()
		if len(uids) == 0 {
			continue
		}
		if len(uids) > 50 {
			uids = uids[len(uids)-50:]
		}

		var uidSet imap.UIDSet
		for _, u := range uids {
			uidSet.AddNum(u)
		}

		bodyItem := &imap.FetchItemBodySection{Peek: true}
		msgs, err := client.Fetch(uidSet, &imap.FetchOptions{
			UID:         true,
			BodySection: []*imap.FetchItemBodySection{bodyItem},
		}).Collect()
		if err != nil {
			continue
		}

		var matchUIDs imap.UIDSet
		var matched []RescuedMessage
		for _, m := range msgs {
			raw := m.FindBodySection(bodyItem)
			if len(raw) == 0 {
				continue
			}
			parsed, err := ParseAndClassify(raw, "", warmupTag)
			if err != nil || parsed.EventType != "warmup_reply" {
				continue
			}
			matchUIDs.AddNum(m.UID)
			matched = append(matched, RescuedMessage{
				UID:          m.UID,
				Folder:       folder,
				RFCMessageID: parsed.RFCMessageID,
				FromEmail:    parsed.FromEmail,
				Subject:      parsed.Subject,
			})
		}

		if len(matched) == 0 {
			continue
		}

		// Flag \Flagged before moving to INBOX.
		_ = client.Store(matchUIDs, &imap.StoreFlags{
			Op:     imap.StoreFlagsAdd,
			Silent: true,
			Flags:  []imap.Flag{imap.FlagFlagged},
		}, nil).Close()

		if hasMove {
			if _, err := client.Move(matchUIDs, "INBOX").Wait(); err != nil {
				continue
			}
		} else {
			if _, err := client.Copy(matchUIDs, "INBOX").Wait(); err != nil {
				continue
			}
			_ = client.Store(matchUIDs, &imap.StoreFlags{
				Op:     imap.StoreFlagsAdd,
				Silent: true,
				Flags:  []imap.Flag{imap.FlagDeleted},
			}, nil).Close()
			_ = client.Expunge().Close()
		}

		rescued = append(rescued, matched...)
	}

	return rescued, nil
}

func findSpamFolders(boxes []*imap.ListData) []string {
	var folders []string
	seen := make(map[string]struct{})
	for _, b := range boxes {
		if strings.EqualFold(b.Mailbox, "INBOX") {
			continue
		}
		isSpam := false
		for _, attr := range b.Attrs {
			if attr == imap.MailboxAttrJunk {
				isSpam = true
				break
			}
		}
		lower := strings.ToLower(b.Mailbox)
		if !isSpam {
			switch {
			case lower == "spam", lower == "junk", lower == "bulk", lower == "bulk mail",
				strings.HasSuffix(lower, "/spam"), strings.HasSuffix(lower, "/junk"),
				strings.HasSuffix(lower, ".spam"), strings.HasSuffix(lower, ".junk"):
				isSpam = true
			}
		}
		if isSpam {
			if _, dup := seen[b.Mailbox]; !dup {
				seen[b.Mailbox] = struct{}{}
				folders = append(folders, b.Mailbox)
			}
		}
	}
	return folders
}

// WaitIDLE enters IMAP IDLE on INBOX until a mailbox update arrives, timeout elapses, or ctx cancels.
func WaitIDLE(ctx context.Context, client *imapclient.Client, notifyCh <-chan struct{}, timeout time.Duration) error {
	if _, err := client.Select("INBOX", nil).Wait(); err != nil {
		return err
	}
	idleCmd, err := client.Idle()
	if err != nil {
		return err
	}
	timer := time.NewTimer(timeout)
	defer timer.Stop()

	select {
	case <-ctx.Done():
	case <-notifyCh:
	case <-timer.C:
	}

	if err := idleCmd.Close(); err != nil {
		return err
	}
	return idleCmd.Wait()
}
