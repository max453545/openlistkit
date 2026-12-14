package sender

import (
	"bytes"
	"fmt"
	"mime"
	"mime/quotedprintable"
	"net/mail"
	"strings"
	"time"
)

// EmailParams defines the fields used to construct an RFC 5322 plaintext MIME message.
type EmailParams struct {
	FromName       string
	FromEmail      string
	ToEmail        string
	Subject        string
	BodyText       string
	MessageID      string
	InReplyTo      string
	References     string
	UnsubscribeURL string
	IsWarmup       bool
	WarmupTag      string
	Date           time.Time
}

// BuildPlaintextMIME renders a clean RFC 5322 plaintext MIME email with CRLF line endings,
// threading headers (Message-ID, In-Reply-To, References), and RFC 8058 List-Unsubscribe headers.
func BuildPlaintextMIME(p EmailParams) ([]byte, string, error) {
	fromEmail := sanitizeHeaderVal(p.FromEmail)
	toEmail := sanitizeHeaderVal(p.ToEmail)
	if fromEmail == "" || toEmail == "" {
		return nil, "", fmt.Errorf("from_email and to_email are required")
	}

	msgID := EnsureBracketedID(sanitizeHeaderVal(p.MessageID))
	if msgID == "" {
		return nil, "", fmt.Errorf("message_id is required")
	}

	date := p.Date
	if date.IsZero() {
		date = time.Now().UTC()
	}

	fromAddr := (&mail.Address{Name: sanitizeHeaderVal(p.FromName), Address: fromEmail}).String()
	subject := mime.QEncoding.Encode("utf-8", sanitizeHeaderVal(p.Subject))

	var buf bytes.Buffer
	writeHeader := func(k, v string) {
		buf.WriteString(k)
		buf.WriteString(": ")
		buf.WriteString(v)
		buf.WriteString("\r\n")
	}

	writeHeader("From", fromAddr)
	writeHeader("To", toEmail)
	writeHeader("Subject", subject)
	writeHeader("Date", date.UTC().Format(time.RFC1123Z))
	writeHeader("Message-ID", msgID)

	if inReplyTo := EnsureBracketedID(sanitizeHeaderVal(p.InReplyTo)); inReplyTo != "" {
		writeHeader("In-Reply-To", inReplyTo)
	}
	if refs := normalizeReferences(sanitizeHeaderVal(p.References)); refs != "" {
		writeHeader("References", refs)
	}

	if unsub := sanitizeHeaderVal(p.UnsubscribeURL); unsub != "" {
		unsub = strings.TrimPrefix(strings.TrimSuffix(unsub, ">"), "<")
		writeHeader("List-Unsubscribe", "<"+unsub+">")
		writeHeader("List-Unsubscribe-Post", "List-Unsubscribe=One-Click")
	}

	if p.IsWarmup {
		tag := sanitizeHeaderVal(p.WarmupTag)
		if tag == "" {
			tag = "OLK-WARMUP"
		}
		writeHeader("X-OpenListKit-Warmup", tag)
	}

	writeHeader("MIME-Version", "1.0")
	writeHeader("Content-Type", `text/plain; charset="utf-8"`)
	writeHeader("Content-Transfer-Encoding", "quoted-printable")
	buf.WriteString("\r\n")

	qp := quotedprintable.NewWriter(&buf)
	normalizedBody := strings.ReplaceAll(p.BodyText, "\r\n", "\n")
	normalizedBody = strings.ReplaceAll(normalizedBody, "\n", "\r\n")
	if _, err := qp.Write([]byte(normalizedBody)); err != nil {
		return nil, "", err
	}
	if err := qp.Close(); err != nil {
		return nil, "", err
	}

	return buf.Bytes(), msgID, nil
}

// EnsureBracketedID normalizes a Message-ID into <...> form.
func EnsureBracketedID(id string) string {
	trimmed := strings.TrimSpace(id)
	if trimmed == "" {
		return ""
	}
	if strings.HasPrefix(trimmed, "<") && strings.HasSuffix(trimmed, ">") {
		return trimmed
	}
	trimmed = strings.TrimPrefix(strings.TrimSuffix(trimmed, ">"), "<")
	return "<" + trimmed + ">"
}

func normalizeReferences(refs string) string {
	fields := strings.Fields(refs)
	if len(fields) == 0 {
		return ""
	}
	for i, f := range fields {
		fields[i] = EnsureBracketedID(f)
	}
	return strings.Join(fields, " ")
}

func sanitizeHeaderVal(s string) string {
	s = strings.ReplaceAll(s, "\r", "")
	s = strings.ReplaceAll(s, "\n", "")
	return strings.TrimSpace(s)
}
