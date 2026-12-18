package config

import "testing"

func TestLoadSMTPSendJitterNormalization(t *testing.T) {
	t.Run("defaults_to_zero", func(t *testing.T) {
		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "")
		cfg, err := Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 0 || cfg.SMTPSendJitterMaxMS != 0 {
			t.Fatalf("expected 0/0 defaults, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}
	})

	t.Run("clamps_negative_values_to_zero", func(t *testing.T) {
		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "-50")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "-10")
		cfg, err := Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 0 || cfg.SMTPSendJitterMaxMS != 0 {
			t.Fatalf("expected 0/0 after clamping negatives, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}

		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "-25")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "250")
		cfg, err = Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 0 || cfg.SMTPSendJitterMaxMS != 250 {
			t.Fatalf("expected 0/250, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}
	})

	t.Run("normalizes_max_below_min", func(t *testing.T) {
		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "300")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "100")
		cfg, err := Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 300 || cfg.SMTPSendJitterMaxMS != 300 {
			t.Fatalf("expected 300/300, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}

		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "200")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "-5")
		cfg, err = Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 200 || cfg.SMTPSendJitterMaxMS != 200 {
			t.Fatalf("expected 200/200, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}
	})

	t.Run("preserves_valid_range", func(t *testing.T) {
		t.Setenv("SMTP_SEND_JITTER_MIN_MS", "15000")
		t.Setenv("SMTP_SEND_JITTER_MAX_MS", "45000")
		cfg, err := Load()
		if err != nil {
			t.Fatalf("Load: %v", err)
		}
		if cfg.SMTPSendJitterMinMS != 15000 || cfg.SMTPSendJitterMaxMS != 45000 {
			t.Fatalf("expected 15000/45000, got %d/%d", cfg.SMTPSendJitterMinMS, cfg.SMTPSendJitterMaxMS)
		}
	})
}
