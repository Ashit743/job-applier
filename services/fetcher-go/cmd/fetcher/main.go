package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/kafkaworker"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/worker"
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))

	addr := os.Getenv("FETCHER_ADDR")
	if addr == "" {
		addr = "127.0.0.1:8090" // loopback-only default for local single-user security
	}
	maxWorkers := 14
	if raw := os.Getenv("FETCHER_MAX_WORKERS"); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 && n <= 64 {
			maxWorkers = n
		}
	}

	dispatcher := worker.NewDispatcher(maxWorkers)
	srv := &http.Server{
		Addr:              addr,
		Handler:           worker.NewHandler(dispatcher, logger),
		ReadHeaderTimeout: 5 * time.Second,
		WriteTimeout:      180 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	// Shared shutdown context drains both HTTP and optional Kafka consumer on Ctrl+C / SIGTERM.
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	if rawBrokers := strings.TrimSpace(os.Getenv("KAFKA_BROKERS")); rawBrokers != "" {
		var brokers []string
		for _, b := range strings.Split(rawBrokers, ",") {
			if s := strings.TrimSpace(b); s != "" {
				brokers = append(brokers, s)
			}
		}
		groupID := strings.TrimSpace(os.Getenv("KAFKA_GROUP_ID"))
		go func() {
			if err := kafkaworker.RunConsumer(ctx, brokers, groupID, dispatcher, logger); err != nil {
				logger.Error("kafka consumer exited with error", "error", err)
			}
		}()
	}

	go func() {
		logger.Info("fetcher-go listening",
			"addr", addr,
			"max_workers", maxWorkers,
			"contracts_version", contracts.Version,
		)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			logger.Error("server exited with error", "error", err)
			os.Exit(1)
		}
	}()

	<-ctx.Done()
	logger.Info("shutdown signal received; draining active batches")

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		logger.Error("graceful shutdown failed", "error", err)
		os.Exit(1)
	}
	logger.Info("fetcher-go stopped cleanly")
}
