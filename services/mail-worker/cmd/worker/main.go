package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"

	"github.com/openlistkit/openlistkit/services/mail-worker/internal/config"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/crypto"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/health"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/imap"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/sender"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/store"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/verifier"
	"github.com/openlistkit/openlistkit/services/mail-worker/internal/warmup"
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: slog.LevelInfo}))

	cfg, err := config.Load()
	if err != nil {
		logger.Error("failed to load config", "error", err)
		os.Exit(1)
	}

	vault, err := crypto.NewVaultFromHex(cfg.EncryptionMasterKey)
	if err != nil {
		logger.Error("failed to initialize vault", "error", err)
		os.Exit(1)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	pg, err := store.NewPostgresStore(ctx, cfg.DatabaseURL)
	if err != nil {
		logger.Error("failed to connect postgres", "error", err)
		os.Exit(1)
	}
	defer pg.Close()

	rdb, err := store.NewRedisStore(cfg.RedisURL)
	if err != nil {
		logger.Error("failed to connect redis", "error", err)
		os.Exit(1)
	}
	defer func() { _ = rdb.Close() }()

	if err := rdb.EnsureConsumerGroup(ctx, store.StreamVerifyJobs, store.VerifyConsumerGroup); err != nil {
		logger.Warn("ensure verify consumer group failed", "error", err)
	}
	if err := rdb.EnsureConsumerGroup(ctx, store.StreamSendJobs, store.SendConsumerGroup); err != nil {
		logger.Warn("ensure send consumer group failed", "error", err)
	}

	metrics := &health.Metrics{}
	healthSrv := health.NewServer(pg, rdb, metrics)
	httpSrv := &http.Server{
		Addr:              cfg.HTTPAddr,
		Handler:           healthSrv.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
	}

	verifyEngine, err := verifier.NewEngine(cfg, verifier.NewCombinedStore(pg, rdb), metrics, logger)
	if err != nil {
		logger.Error("failed to init verifier engine", "error", err)
		os.Exit(1)
	}

	sendEngine := sender.NewEngine(cfg, sender.NewCombinedStore(pg, rdb), vault, metrics, logger)
	warmupEngine := warmup.NewEngine(cfg, warmup.NewCombinedStore(pg, rdb), vault, metrics, logger)
	imapWatcher := imap.NewWatcher(cfg, imap.NewCombinedStore(pg, rdb), vault, metrics, logger)
	imapWatcher.WarmupHandler = warmupEngine.HandleInboundWarmup

	var wg sync.WaitGroup

	// 1. Health & Prometheus HTTP Server (:8081)
	wg.Add(1)
	go func() {
		defer wg.Done()
		logger.Info("http server listening", "addr", cfg.HTTPAddr)
		if err := httpSrv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			logger.Error("http server error", "error", err)
			stop()
		}
	}()

	// 2. M1 Email Verification Stream Consumer
	wg.Add(1)
	go func() {
		defer wg.Done()
		if err := verifier.RunConsumer(ctx, rdb, verifyEngine, cfg.SMTPVerifyConcurrency, logger); err != nil {
			logger.Error("verify consumer stopped with error", "error", err)
		}
	}()

	// 3. M1 Greylist Retry Ticker
	wg.Add(1)
	go func() {
		defer wg.Done()
		verifier.RunGreylistTicker(ctx, rdb, cfg.GreylistPollInterval, logger)
	}()

	// 4. M3 Outbound SMTP Sender Stream Consumer
	wg.Add(1)
	go func() {
		defer wg.Done()
		if err := sender.RunConsumer(ctx, rdb, sendEngine, cfg.SendConcurrency, logger); err != nil {
			logger.Error("send consumer stopped with error", "error", err)
		}
	}()

	// 5. M4 IMAP & Mailpit Inbound Watcher
	wg.Add(1)
	go func() {
		defer wg.Done()
		if err := imapWatcher.Run(ctx); err != nil {
			logger.Error("imap watcher stopped with error", "error", err)
		}
	}()

	// 6. M6 Phase 2 Warmup Ring & Spam Rescue Engine
	wg.Add(1)
	go func() {
		defer wg.Done()
		if err := warmupEngine.Run(ctx); err != nil {
			logger.Error("warmup engine stopped with error", "error", err)
		}
	}()

	<-ctx.Done()
	logger.Info("shutting down mail-worker")

	shutCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	_ = httpSrv.Shutdown(shutCtx)

	wg.Wait()
	logger.Info("mail-worker stopped cleanly")
}
