package imap

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"io"
	"mime"
	"mime/multipart"
	"mime/quotedprintable"
	"net/mail"
	"net/textproto"
	"regexp"
	"strings"
)

var (
	smtpDSNCodeRe  = regexp.MustCompile(`\b([45]\d{2}\s+[45]\.\d+\.\d+)\b`)
	dsnStatusRe    = regexp.MustCompile(`\b([45]\.\d+\.\d+)\b`)
	smtpCodeRe     = regexp.MustCompile(`\b(5[0-5]\d|4[25]\d)\b`)
	htmlTagRe      = regexp.MustCompile(`<[^>]+>`)
	multiSpaceRe   = regexp.MustCompile(`[ \t]+`)
	bounceSubjHint = []string{
		"delivery status notification",
		"undelivered mail",
		"mail delivery failed",
		"returned mail",
		"failure notice",
		"undeliverable:",
		"delivery failure",
		"couldn't be delivered",
		"could not be delivered",
	}
	oofPhrases = []string{
		"out of office",
		"automatic reply",
		"auto-reply",
		"auto reply",
		"away from the office",
		"currently out of the office",
		"on vacation",
		"annual leave",
		"ooo:",
	}
)

// ParsedInbound represents a normalized and classified inbound email ready for stream:inbound_events.
type ParsedInbound struct {
	EventType    string // "reply" | "bounce" | "oof" | "unsubscribe" | "warmup_reply"
	FromEmail    string
	ToEmail      string
	Subject      string
	BodyText     string
	RFCMessageID string
	InReplyTo    string
	References   string
	BounceCode   string
	WarmupTag    string
}

type dsnInfo struct {
	isDSN            bool
	action           string
	status           string
	diagnostic       string
	finalRecipient   string
	originalMsgID    string
	originalTo       string
	hasDeliveryStats bool
}

// ParseAndClassify parses an RFC 5322/MIME message and classifies it into reply, bounce,
// oof, unsubscribe, or warmup_reply according to SPEC.md.
func ParseAndClassify(raw []byte, fallbackToEmail string, warmupTag string) (*ParsedInbound, error) {
	if warmupTag == "" {
		warmupTag = "OLK-WARMUP"
	}
	msg, err := mail.ReadMessage(bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}

	hdr := msg.Header
	fromEmail := extractFirstEmail(hdr.Get("From"))
	toEmail := extractFirstEmail(hdr.Get("To"))
	if toEmail == "" {
		toEmail = extractFirstEmail(hdr.Get("Delivered-To"))
	}
	if toEmail == "" {
		toEmail = strings.ToLower(strings.TrimSpace(fallbackToEmail))
	}

	subject := decodeHeader(hdr.Get("Subject"))
	rfcMsgID := strings.TrimSpace(hdr.Get("Message-ID"))
	inReplyTo := strings.TrimSpace(hdr.Get("In-Reply-To"))
	references := strings.TrimSpace(hdr.Get("References"))
	warmupHeader := strings.TrimSpace(hdr.Get("X-OpenListKit-Warmup"))

	contentType := hdr.Get("Content-Type")
	cte := hdr.Get("Content-Transfer-Encoding")

	var textBodies []string
	var htmlBodies []string
	var dsn dsnInfo

	if err := walkMIMEPart(contentType, cte, msg.Body, &textBodies, &htmlBodies, &dsn); err != nil {
		// Fall back cleanly if malformed MIME body.
		if len(textBodies) == 0 && len(htmlBodies) == 0 {
			rawBody, _ := io.ReadAll(msg.Body)
			if len(rawBody) > 0 {
				textBodies = append(textBodies, string(rawBody))
			}
		}
	}

	bodyText := strings.TrimSpace(strings.Join(textBodies, "\n\n"))
	if bodyText == "" && len(htmlBodies) > 0 {
		bodyText = stripHTML(strings.Join(htmlBodies, "\n"))
	}

	if inReplyTo == "" && dsn.originalMsgID != "" {
		inReplyTo = dsn.originalMsgID
	}
	if dsn.originalMsgID != "" && !strings.Contains(references, dsn.originalMsgID) {
		if references == "" {
			references = dsn.originalMsgID
		} else {
			references = references + " " + dsn.originalMsgID
		}
	}

	eventType, bounceCode := classifyMessage(hdr, fromEmail, subject, bodyText, warmupHeader, warmupTag, dsn)

	return &ParsedInbound{
		EventType:    eventType,
		FromEmail:    fromEmail,
		ToEmail:      toEmail,
		Subject:      subject,
		BodyText:     bodyText,
		RFCMessageID: rfcMsgID,
		InReplyTo:    inReplyTo,
		References:   references,
		BounceCode:   bounceCode,
		WarmupTag:    warmupHeader,
	}, nil
}

func walkMIMEPart(
	contentType string,
	cte string,
	r io.Reader,
	textBodies *[]string,
	htmlBodies *[]string,
	dsn *dsnInfo,
) error {
	if contentType == "" {
		contentType = "text/plain; charset=utf-8"
	}
	mediaType, params, err := mime.ParseMediaType(contentType)
	if err != nil {
		mediaType = "text/plain"
		params = map[string]string{}
	}
	mediaType = strings.ToLower(mediaType)

	if strings.HasPrefix(mediaType, "multipart/") {
		if mediaType == "multipart/report" && strings.EqualFold(params["report-type"], "delivery-status") {
			dsn.isDSN = true
		}
		boundary := params["boundary"]
		if boundary == "" {
			return nil
		}
		mr := multipart.NewReader(r, boundary)
		for {
			part, err := mr.NextPart()
			if err == io.EOF {
				break
			}
			if err != nil {
				return err
			}
			partCT := part.Header.Get("Content-Type")
			partCTE := part.Header.Get("Content-Transfer-Encoding")
			_ = walkMIMEPart(partCT, partCTE, part, textBodies, htmlBodies, dsn)
			_ = part.Close()
		}
		return nil
	}

	decodedReader := decodeTransferEncoding(r, cte)
	payload, err := io.ReadAll(io.LimitReader(decodedReader, 2<<20))
	if err != nil {
		return err
	}

	switch mediaType {
	case "text/plain":
		*textBodies = append(*textBodies, strings.TrimSpace(string(payload)))
	case "text/html":
		*htmlBodies = append(*htmlBodies, strings.TrimSpace(string(payload)))
	case "message/delivery-status":
		dsn.isDSN = true
		dsn.hasDeliveryStats = true
		parseDeliveryStatus(payload, dsn)
	case "message/rfc822", "text/rfc822-headers":
		if orig, err := mail.ReadMessage(bytes.NewReader(payload)); err == nil {
			if mid := strings.TrimSpace(orig.Header.Get("Message-ID")); mid != "" && dsn.originalMsgID == "" {
				dsn.originalMsgID = mid
			}
			if to := extractFirstEmail(orig.Header.Get("To")); to != "" && dsn.originalTo == "" {
				dsn.originalTo = to
			}
		}
	}
	return nil
}

func parseDeliveryStatus(payload []byte, dsn *dsnInfo) {
	// message/delivery-status contains RFC 822-like header blocks separated by blank lines.
	normalized := strings.ReplaceAll(string(payload), "\r\n", "\n")
	blocks := strings.Split(normalized, "\n\n")
	for _, block := range blocks {
		block = strings.TrimSpace(block)
		if block == "" {
			continue
		}
		tp := textproto.NewReader(bufio.NewReader(strings.NewReader(block + "\n\n")))
		hdr, err := tp.ReadMIMEHeader()
		if err != nil && len(hdr) == 0 {
			continue
		}
		if v := strings.ToLower(strings.TrimSpace(hdr.Get("Action"))); v != "" {
			dsn.action = v
		}
		if v := strings.TrimSpace(hdr.Get("Status")); v != "" {
			dsn.status = v
		}
		if v := strings.TrimSpace(hdr.Get("Diagnostic-Code")); v != "" {
			dsn.diagnostic = v
		}
		if v := strings.TrimSpace(hdr.Get("Final-Recipient")); v != "" {
			dsn.finalRecipient = v
		}
	}
}

func classifyMessage(
	hdr mail.Header,
	fromEmail string,
	subject string,
	body string,
	warmupHeader string,
	warmupTag string,
	dsn dsnInfo,
) (eventType string, bounceCode string) {
	subjLower := strings.ToLower(subject)
	bodyLower := strings.ToLower(body)
	fromLower := strings.ToLower(fromEmail)

	// 1. Bounce detection (RFC 3464 DSN or MAILER-DAEMON / 5xx diagnostic).
	isDSNFailed := dsn.isDSN && (dsn.action == "failed" || strings.HasPrefix(dsn.status, "5.") || strings.HasPrefix(dsn.status, "4.") || dsn.hasDeliveryStats)
	isDaemon := strings.HasPrefix(fromLower, "mailer-daemon@") || strings.HasPrefix(fromLower, "postmaster@")
	hasBouncePhrase := containsAny(subjLower, bounceSubjHint) || (isDaemon && (strings.Contains(bodyLower, "550") || strings.Contains(bodyLower, "undeliver")))
	if isDSNFailed || (isDaemon && (hasBouncePhrase || dsn.isDSN)) || containsAny(subjLower, []string{"delivery status notification (failure)", "undelivered mail returned to sender"}) {
		code := extractBounceCode(dsn, subject+"\n"+body)
		return "bounce", code
	}

	// 2. Warmup detection (OLK-WARMUP header/tag).
	tagLower := strings.ToLower(warmupTag)
	if warmupHeader != "" || strings.Contains(subjLower, tagLower) || strings.Contains(bodyLower, tagLower) {
		return "warmup_reply", ""
	}

	// 3. Out-Of-Office / Auto-Responder detection.
	autoSub := strings.ToLower(strings.TrimSpace(hdr.Get("Auto-Submitted")))
	if (autoSub != "" && autoSub != "no") ||
		strings.EqualFold(strings.TrimSpace(hdr.Get("X-Autoreply")), "yes") ||
		strings.EqualFold(strings.TrimSpace(hdr.Get("X-Autorespond")), "yes") ||
		strings.Contains(strings.ToLower(hdr.Get("Precedence")), "auto_reply") ||
		containsAny(subjLower, oofPhrases) ||
		containsAny(bodyLower, oofPhrases) {
		return "oof", ""
	}

	// 4. Explicit email unsubscribe request.
	if strings.Contains(subjLower, "unsubscribe") ||
		strings.TrimSpace(bodyLower) == "unsubscribe" ||
		strings.Contains(bodyLower, "please unsubscribe") ||
		strings.Contains(bodyLower, "remove me from your list") {
		return "unsubscribe", ""
	}

	// 5. Standard human reply.
	return "reply", ""
}

func extractBounceCode(dsn dsnInfo, text string) string {
	// Prefer explicit "550 5.1.1" style code from Diagnostic-Code or body.
	if dsn.diagnostic != "" {
		if m := smtpDSNCodeRe.FindStringSubmatch(dsn.diagnostic); len(m) > 1 {
			return m[1]
		}
		if smtp := smtpCodeRe.FindString(dsn.diagnostic); smtp != "" && dsn.status != "" {
			return smtp + " " + dsn.status
		}
		if smtp := smtpCodeRe.FindString(dsn.diagnostic); smtp != "" {
			return smtp
		}
	}
	if m := smtpDSNCodeRe.FindStringSubmatch(text); len(m) > 1 {
		return m[1]
	}
	if dsn.status != "" {
		if smtp := smtpCodeRe.FindString(text); smtp != "" {
			return smtp + " " + dsn.status
		}
		return dsn.status
	}
	if m := dsnStatusRe.FindStringSubmatch(text); len(m) > 1 {
		return m[1]
	}
	if m := smtpCodeRe.FindStringSubmatch(text); len(m) > 1 {
		return m[1]
	}
	return "550"
}

func decodeTransferEncoding(r io.Reader, cte string) io.Reader {
	switch strings.ToLower(strings.TrimSpace(cte)) {
	case "quoted-printable":
		return quotedprintable.NewReader(r)
	case "base64":
		return base64.NewDecoder(base64.StdEncoding, r)
	default:
		return r
	}
}

func decodeHeader(raw string) string {
	dec := &mime.WordDecoder{}
	out, err := dec.DecodeHeader(raw)
	if err != nil {
		return strings.TrimSpace(raw)
	}
	return strings.TrimSpace(out)
}

func extractFirstEmail(raw string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	if addrs, err := mail.ParseAddressList(raw); err == nil && len(addrs) > 0 {
		return strings.ToLower(strings.TrimSpace(addrs[0].Address))
	}
	if addr, err := mail.ParseAddress(raw); err == nil {
		return strings.ToLower(strings.TrimSpace(addr.Address))
	}
	return ""
}

func stripHTML(in string) string {
	s := htmlTagRe.ReplaceAllString(in, " ")
	s = multiSpaceRe.ReplaceAllString(s, " ")
	return strings.TrimSpace(s)
}

func containsAny(haystack string, needles []string) bool {
	for _, n := range needles {
		if strings.Contains(haystack, n) {
			return true
		}
	}
	return false
}
