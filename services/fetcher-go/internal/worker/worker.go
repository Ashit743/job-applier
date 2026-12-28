// Package worker routes FetchBatchRequest targets through a bounded goroutine pool
// sharing ONE safenet HTTP pool and ONE limiter.Limiter, and exposes the HTTP handler.
package worker

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/ats"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/enricher"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/enterprise"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/jsonld"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/probe"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

const maxRequestBytes = 10 << 20 // 10 MB cap on incoming FetchBatchRequest JSON (matches Redpanda sync.requested)

// Dispatcher owns the shared limiter, pooled HTTP clients, and adapter instances.
type Dispatcher struct {
	atsClient    ats.Fetcher
	jsonldClient ats.Fetcher
	entClient    ats.Fetcher
	enrichClient ats.Fetcher
	probeClient  ats.Fetcher
	maxWorkers   int
}

// NewDispatcher wires all production adapters onto ONE shared HTTP client pool & limiter.
func NewDispatcher(maxWorkers int) *Dispatcher {
	if maxWorkers <= 0 {
		maxWorkers = 14
	}
	sharedHTTP := safenet.NewClient(safenet.WithTimeout(25 * time.Second))
	sharedLim := limiter.New(limiter.WithGlobalLimit(maxWorkers), limiter.WithDefaultPerHost(2))

	return &Dispatcher{
		atsClient:    ats.New(ats.WithHTTPClient(sharedHTTP), ats.WithLimiter(sharedLim)),
		jsonldClient: jsonld.New(jsonld.WithHTTPClient(sharedHTTP), jsonld.WithLimiter(sharedLim)),
		entClient:    enterprise.New(enterprise.WithHTTPClient(sharedHTTP), enterprise.WithLimiter(sharedLim)),
		enrichClient: enricher.New(enricher.WithHTTPClient(sharedHTTP), enricher.WithLimiter(sharedLim)),
		probeClient:  probe.New(),
		maxWorkers:   maxWorkers,
	}
}

func (d *Dispatcher) dispatchOne(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult {
	src := strings.ToLower(strings.TrimSpace(target.SourceName))
	switch target.TargetType {
	case contracts.TargetATSBoard:
		return d.atsClient.Fetch(ctx, target)
	case contracts.TargetEnterprisePortal:
		if src == "rippling_ats" {
			return d.atsClient.Fetch(ctx, target)
		}
		if src == "sitemap_jsonld" {
			return d.jsonldClient.Fetch(ctx, target)
		}
		return d.entClient.Fetch(ctx, target)
	case contracts.TargetSitemapJSONLD:
		return d.jsonldClient.Fetch(ctx, target)
	case contracts.TargetEnrichJD, contracts.TargetLivenessCheck:
		return d.enrichClient.Fetch(ctx, target)
	case contracts.TargetProbeATS:
		return d.probeClient.Fetch(ctx, target)
	default:
		return contracts.FetchBatchResult{
			SchemaVersion: contracts.Version,
			CommandID:     target.CommandID,
			TargetType:    target.TargetType,
			SourceName:    src,
			CompanyName:   target.CompanyName,
			Host:          target.Host,
			Status:        contracts.StatusError,
			ErrorType:     "invalid_target_type",
			Error:         fmt.Sprintf("unsupported target_type %q", target.TargetType),
		}
	}
}

// RunBatch executes all targets concurrently using a fixed worker pool.
// Each goroutine writes only to its own slice index `results[job.idx]` (race-free without a mutex).
func (d *Dispatcher) RunBatch(ctx context.Context, req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
	n := len(req.Targets)
	results := make([]contracts.FetchBatchResult, n)
	if n == 0 {
		return results
	}

	type workItem struct {
		idx    int
		target contracts.FetchTarget
	}
	jobs := make(chan workItem, n)
	for i, t := range req.Targets {
		jobs <- workItem{idx: i, target: t}
	}
	close(jobs)

	workers := d.maxWorkers
	if workers > n {
		workers = n
	}

	var wg sync.WaitGroup
	wg.Add(workers)
	for w := 0; w < workers; w++ {
		go func() {
			defer wg.Done()
			for item := range jobs {
				if ctx.Err() != nil {
					results[item.idx] = contracts.FetchBatchResult{
						SchemaVersion: contracts.Version,
						CommandID:     item.target.CommandID,
						RunID:         req.RunID,
						TargetType:    item.target.TargetType,
						SourceName:    item.target.SourceName,
						CompanyName:   item.target.CompanyName,
						Host:          item.target.Host,
						Status:        contracts.StatusError,
						Postings:      []contracts.RawPosting{},
						ErrorType:     "cancelled",
						Error:         ctx.Err().Error(),
					}
					continue
				}
				r := d.dispatchOne(ctx, item.target)
				r.RunID = req.RunID
				r.SchemaVersion = contracts.Version
				if r.Postings == nil {
					// Go encodes nil slices as JSON `null`; Python Pydantic expects `[]`.
					r.Postings = []contracts.RawPosting{}
				}
				results[item.idx] = r
			}
		}()
	}
	wg.Wait()
	return results
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

// NewHandler mounts GET /healthz, GET /readyz, and POST /v1/fetch-batch onto a standard net/http ServeMux.
func NewHandler(d *Dispatcher, logger *slog.Logger) http.Handler {
	return NewHandlerWithReadiness(d, logger, nil)
}

// NewHandlerWithReadiness mounts the HTTP endpoints with a custom readiness probe callback for /readyz.
func NewHandlerWithReadiness(d *Dispatcher, logger *slog.Logger, readyFn func() bool) http.Handler {
	if logger == nil {
		logger = slog.New(slog.NewJSONHandler(io.Discard, nil))
	}
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{
			"status":            "ok",
			"service":           "fetcher-go",
			"contracts_version": contracts.Version,
		})
	})

	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, _ *http.Request) {
		if readyFn != nil && !readyFn() {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{
				"status":            "not_ready",
				"service":           "fetcher-go",
				"contracts_version": contracts.Version,
			})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{
			"status":            "ready",
			"service":           "fetcher-go",
			"contracts_version": contracts.Version,
		})
	})

	mux.HandleFunc("POST /v1/fetch-batch", func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		r.Body = http.MaxBytesReader(w, r.Body, maxRequestBytes)
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "failed reading request body: " + err.Error()})
			return
		}
		var req contracts.FetchBatchRequest
		dec := json.NewDecoder(bytes.NewReader(raw))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid FetchBatchRequest JSON: " + err.Error()})
			return
		}
		if req.CommandID == "" || req.RunID == "" {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "command_id and run_id are required"})
			return
		}

		results := d.RunBatch(r.Context(), req)
		durMS := time.Since(start).Milliseconds()
		logger.Info("fetch-batch completed",
			"command_id", req.CommandID,
			"run_id", req.RunID,
			"targets", len(req.Targets),
			"duration_ms", durMS,
		)
		writeJSON(w, http.StatusOK, map[string]any{
			"schema_version": contracts.Version,
			"command_id":     req.CommandID,
			"run_id":         req.RunID,
			"results":        results,
		})
	})

	return mux
}
