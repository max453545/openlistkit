package config

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

// Config holds all runtime settings for the OpenListKit Go mail-worker service.
type Config struct {
	DatabaseURL              string
	RedisURL                 string
	EncryptionMasterKey      string
	HTTPAddr                 string
	SMTPVerifyProxyURL       string
	SMTPHeloDomain           string
	SMTPProbeFrom            string
	SMTPVerifyPort           int
	SMTPVerifyMode           string // "live" (default) or "sandbox"
	SMTPVerifyTimeout        time.Duration
	SMTPVerifyConcurrency    int
	SMTPVerifyPerMXLimit     int
	SMTPDefaultHost          string
	SMTPDefaultPort          int
	SMTPTLSInsecureSkip      bool
	SendConcurrency          int
	SMTPSendJitterMinMS      int
	SMTPSendJitterMaxMS      int
	EnforceRampupCeiling     bool
	MailpitAPIURL            string
	IMAPPollInterval         time.Duration
	GreylistPollInterval     time.Duration
	WarmupTickInterval       time.Duration
	ExternalCatchAllProvider string
	ExternalCatchAllAPIKey   string
	ExternalCatchAllBaseURL  string
}

// Load reads configuration from environment variables with safe local defaults.
func Load() (*Config, error) {
	dbURL := getenv("DATABASE_URL", "postgresql://openlistkit:openlistkit@localhost:5432/openlistkit")
	dbURL = strings.Replace(dbURL, "postgresql+asyncpg://", "postgresql://", 1)

	cfg := &Config{
		DatabaseURL:              dbURL,
		RedisURL:                 getenv("REDIS_URL", "redis://localhost:6379/0"),
		EncryptionMasterKey:      strings.TrimSpace(getenv("ENCRYPTION_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")),
		HTTPAddr:                 getenv("WORKER_HTTP_ADDR", ":8081"),
		SMTPVerifyProxyURL:       strings.TrimSpace(os.Getenv("SMTP_VERIFY_PROXY_URL")),
		SMTPHeloDomain:           getenv("SMTP_HELO_DOMAIN", "verifier.openlistkit.local"),
		SMTPProbeFrom:            getenv("SMTP_PROBE_FROM", "verify@openlistkit.local"),
		SMTPVerifyPort:           getenvInt("SMTP_VERIFY_PORT", 25),
		SMTPVerifyMode:           strings.ToLower(getenv("SMTP_VERIFY_MODE", "live")),
		SMTPVerifyTimeout:        getenvDuration("SMTP_VERIFY_TIMEOUT", 4*time.Second),
		SMTPVerifyConcurrency:    getenvInt("SMTP_VERIFY_CONCURRENCY", 16),
		SMTPVerifyPerMXLimit:     getenvInt("SMTP_VERIFY_PER_MX_CONCURRENCY", 3),
		SMTPDefaultHost:          getenv("SMTP_DEFAULT_HOST", "localhost"),
		SMTPDefaultPort:          getenvInt("SMTP_DEFAULT_PORT", 1025),
		SMTPTLSInsecureSkip:      getenvBool("SMTP_TLS_INSECURE_SKIP_VERIFY", false),
		SendConcurrency:          getenvInt("SEND_CONCURRENCY", 16),
		SMTPSendJitterMinMS:      getenvInt("SMTP_SEND_JITTER_MIN_MS", 0),
		SMTPSendJitterMaxMS:      getenvInt("SMTP_SEND_JITTER_MAX_MS", 0),
		EnforceRampupCeiling:     getenvBool("ENFORCE_RAMPUP_CEILING", false),
		MailpitAPIURL:            NormalizeMailpitBaseURL(getenv("MAILPIT_API_URL", "http://localhost:8025")),
		IMAPPollInterval:         getenvDuration("IMAP_POLL_INTERVAL", 5*time.Second),
		GreylistPollInterval:     getenvDuration("GREYLIST_POLL_INTERVAL", 2*time.Second),
		WarmupTickInterval:       getenvDuration("WARMUP_TICK_INTERVAL", 60*time.Second),
		ExternalCatchAllProvider: strings.ToLower(strings.TrimSpace(os.Getenv("EXTERNAL_CATCHALL_PROVIDER"))),
		ExternalCatchAllAPIKey:   strings.TrimSpace(os.Getenv("EXTERNAL_CATCHALL_API_KEY")),
		ExternalCatchAllBaseURL:  strings.TrimSpace(os.Getenv("EXTERNAL_CATCHALL_BASE_URL")),
	}

	if len(cfg.EncryptionMasterKey) != 64 {
		return nil, fmt.Errorf("ENCRYPTION_MASTER_KEY must be 64 hex chars (32 bytes), got %d chars", len(cfg.EncryptionMasterKey))
	}
	if cfg.SMTPVerifyConcurrency < 1 {
		cfg.SMTPVerifyConcurrency = 1
	}
	if cfg.SMTPVerifyPerMXLimit < 1 {
		cfg.SMTPVerifyPerMXLimit = 1
	}
	if cfg.SendConcurrency < 1 {
		cfg.SendConcurrency = 1
	}
	if cfg.SMTPSendJitterMinMS < 0 {
		cfg.SMTPSendJitterMinMS = 0
	}
	if cfg.SMTPSendJitterMaxMS < 0 {
		cfg.SMTPSendJitterMaxMS = 0
	}
	if cfg.SMTPSendJitterMaxMS < cfg.SMTPSendJitterMinMS {
		cfg.SMTPSendJitterMaxMS = cfg.SMTPSendJitterMinMS
	}
	return cfg, nil
}

// NormalizeMailpitBaseURL normalizes either http://host:8025 or http://host:8025/api/v1
// into the base URL http://host:8025.
func NormalizeMailpitBaseURL(raw string) string {
	trimmed := strings.TrimRight(strings.TrimSpace(raw), "/")
	trimmed = strings.TrimSuffix(trimmed, "/api/v1")
	return trimmed
}

func getenv(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}

func getenvInt(key string, fallback int) int {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	n, err := strconv.Atoi(v)
	if err != nil {
		return fallback
	}
	return n
}

func getenvBool(key string, fallback bool) bool {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	b, err := strconv.ParseBool(v)
	if err != nil {
		return fallback
	}
	return b
}

func getenvDuration(key string, fallback time.Duration) time.Duration {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	d, err := time.ParseDuration(v)
	if err != nil || d <= 0 {
		return fallback
	}
	return d
}
