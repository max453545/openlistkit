package sender

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"net"
	"net/smtp"
	"strconv"
	"strings"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
)

// SMTPMessage encapsulates a rendered outbound email ready for SMTP delivery.
type SMTPMessage struct {
	FromEmail string
	ToEmail   string
	RawMIME   []byte
}

// Transport abstracts SMTP delivery for production and unit tests.
type Transport interface {
	Send(ctx context.Context, mailbox store.Mailbox, creds crypto.MailboxCredentials, msg SMTPMessage) error
}

// NetSMTPTransport sends email over plain SMTP, STARTTLS, or implicit TLS (port 465),
// supporting both username/password PLAIN auth and OAuth2 XOAUTH2 SASL auth.
type NetSMTPTransport struct {
	DefaultHost        string
	DefaultPort        int
	HeloDomain         string
	Timeout            time.Duration
	InsecureSkipVerify bool
}

func (t *NetSMTPTransport) Send(
	ctx context.Context,
	mailbox store.Mailbox,
	creds crypto.MailboxCredentials,
	msg SMTPMessage,
) error {
	host := strings.TrimSpace(mailbox.SMTPHost)
	if host == "" {
		host = t.DefaultHost
	}
	if host == "" {
		host = "localhost"
	}
	port := mailbox.SMTPPort
	if port <= 0 {
		port = t.DefaultPort
	}
	if port <= 0 {
		port = 1025
	}
	timeout := t.Timeout
	if timeout <= 0 {
		timeout = 15 * time.Second
	}

	addr := net.JoinHostPort(host, strconv.Itoa(port))
	dialer := &net.Dialer{Timeout: timeout}
	tlsCfg := &tls.Config{
		ServerName:         host,
		InsecureSkipVerify: t.InsecureSkipVerify,
	}

	var conn net.Conn
	var err error
	if mailbox.SMTPUseTLS && port == 465 {
		tlsDialer := &tls.Dialer{NetDialer: dialer, Config: tlsCfg}
		conn, err = tlsDialer.DialContext(ctx, "tcp", addr)
	} else {
		conn, err = dialer.DialContext(ctx, "tcp", addr)
	}
	if err != nil {
		return fmt.Errorf("smtp dial %s: %w", addr, err)
	}

	if dl, ok := ctx.Deadline(); ok {
		_ = conn.SetDeadline(dl)
	} else {
		_ = conn.SetDeadline(time.Now().Add(timeout))
	}

	client, err := smtp.NewClient(conn, host)
	if err != nil {
		_ = conn.Close()
		return fmt.Errorf("smtp client init: %w", err)
	}
	defer func() { _ = client.Close() }()

	helo := t.HeloDomain
	if helo == "" {
		helo = "localhost"
	}
	if err := client.Hello(helo); err != nil {
		return fmt.Errorf("smtp HELO/EHLO: %w", err)
	}

	if mailbox.SMTPUseTLS && port != 465 {
		if ok, _ := client.Extension("STARTTLS"); ok {
			if err := client.StartTLS(tlsCfg); err != nil {
				return fmt.Errorf("smtp STARTTLS: %w", err)
			}
		}
	}

	if !strings.EqualFold(mailbox.Provider, "mailpit") {
		if hasAuth, _ := client.Extension("AUTH"); hasAuth {
			if auth := selectSMTPAuth(mailbox, creds); auth != nil {
				if err := client.Auth(auth); err != nil {
					return fmt.Errorf("smtp AUTH: %w", err)
				}
			}
		}
	}

	if err := client.Mail(msg.FromEmail); err != nil {
		return fmt.Errorf("smtp MAIL FROM: %w", err)
	}
	if err := client.Rcpt(msg.ToEmail); err != nil {
		return fmt.Errorf("smtp RCPT TO: %w", err)
	}

	wc, err := client.Data()
	if err != nil {
		return fmt.Errorf("smtp DATA: %w", err)
	}
	if _, err := wc.Write(msg.RawMIME); err != nil {
		_ = wc.Close()
		return fmt.Errorf("smtp write body: %w", err)
	}
	if err := wc.Close(); err != nil {
		return fmt.Errorf("smtp close data: %w", err)
	}

	if err := client.Quit(); err != nil {
		// Some mock SMTP servers close immediately after DATA/QUIT; ignore EOF on QUIT.
		if !strings.Contains(strings.ToLower(err.Error()), "eof") {
			return nil
		}
	}
	return nil
}

func selectSMTPAuth(mailbox store.Mailbox, creds crypto.MailboxCredentials) smtp.Auth {
	if strings.EqualFold(mailbox.Provider, "mailpit") {
		return nil
	}
	username := strings.TrimSpace(creds.Username)
	if username == "" {
		username = strings.TrimSpace(mailbox.Email)
	}
	if strings.TrimSpace(creds.AccessToken) != "" {
		return &xoauth2Auth{
			username: username,
			token:    strings.TrimSpace(creds.AccessToken),
		}
	}
	if creds.Password != "" {
		return &flexiblePlainAuth{
			username: username,
			password: creds.Password,
		}
	}
	return nil
}

// xoauth2Auth implements Google/Microsoft SASL XOAUTH2 authentication for net/smtp.
type xoauth2Auth struct {
	username string
	token    string
}

func (a *xoauth2Auth) Start(_ *smtp.ServerInfo) (string, []byte, error) {
	resp := fmt.Sprintf("user=%s\x01auth=Bearer %s\x01\x01", a.username, a.token)
	return "XOAUTH2", []byte(resp), nil
}

func (a *xoauth2Auth) Next(fromServer []byte, more bool) ([]byte, error) {
	if more {
		return nil, errors.New("xoauth2 authentication rejected by server: " + string(fromServer))
	}
	return nil, nil
}

// flexiblePlainAuth supports PLAIN authentication over TLS or local/test relays without net/smtp's localhost restriction.
type flexiblePlainAuth struct {
	username string
	password string
}

func (a *flexiblePlainAuth) Start(_ *smtp.ServerInfo) (string, []byte, error) {
	resp := []byte("\x00" + a.username + "\x00" + a.password)
	return "PLAIN", resp, nil
}

func (a *flexiblePlainAuth) Next(_ []byte, more bool) ([]byte, error) {
	if more {
		return nil, errors.New("unexpected server challenge during PLAIN auth")
	}
	return nil, nil
}
