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
	"sync"
	"sync/atomic"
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

	var brokers []string
	if rawBrokers := strings.TrimSpace(os.Getenv("KAFKA_BROKERS")); rawBrokers != "" {
		for _, b := range strings.Split(rawBrokers, ",") {
			if s := strings.TrimSpace(b); s != "" {
				brokers = append(brokers, s)
			}
		}
	}
	kafkaEnabled := len(brokers) > 0

	var httpReady atomic.Bool
	var kafkaReady atomic.Bool
	readyFn := func() bool {
		if !httpReady.Load() {
			return false
		}
		if kafkaEnabled && !kafkaReady.Load() {
			return false
		}
		return true
	}

	dispatcher := worker.NewDispatcher(maxWorkers)
	srv := &http.Server{
		Addr:              addr,
		Handler:           worker.NewHandlerWithReadiness(dispatcher, logger, readyFn),
		ReadHeaderTimeout: 5 * time.Second,
		WriteTimeout:      180 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	// Shared shutdown context drains both HTTP and optional Kafka consumer on Ctrl+C / SIGTERM.
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	var consumerWG sync.WaitGroup
	if kafkaEnabled {
		groupID := strings.TrimSpace(os.Getenv("KAFKA_GROUP_ID"))
		consumerWG.Add(1)
		go func() {
			defer consumerWG.Done()
			if err := kafkaworker.RunConsumerWithStatus(ctx, brokers, groupID, dispatcher, logger, &kafkaReady); err != nil {
				logger.Error("kafka consumer exited with error", "error", err)
			}
		}()
	}

	go func() {
		httpReady.Store(true)
		logger.Info("fetcher-go listening",
			"addr", addr,
			"max_workers", maxWorkers,
			"contracts_version", contracts.Version,
		)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			httpReady.Store(false)
			logger.Error("server exited with error", "error", err)
			os.Exit(1)
		}
	}()

	<-ctx.Done()
	httpReady.Store(false)
	logger.Info("shutdown signal received; draining active batches")

	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		logger.Error("graceful shutdown failed", "error", err)
		os.Exit(1)
	}

	if kafkaEnabled {
		done := make(chan struct{})
		go func() {
			consumerWG.Wait()
			close(done)
		}()
		timer := time.NewTimer(10 * time.Second)
		select {
		case <-done:
			timer.Stop()
		case <-timer.C:
			logger.Warn("kafka consumer shutdown timed out after 10s")
		}
	}
	logger.Info("fetcher-go stopped cleanly")
}
