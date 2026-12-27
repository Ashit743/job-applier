package worker

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

type stubFetcher struct {
	fn func(ctx context.Context, t contracts.FetchTarget) contracts.FetchBatchResult
}

func (s stubFetcher) Fetch(ctx context.Context, t contracts.FetchTarget) contracts.FetchBatchResult {
	return s.fn(ctx, t)
}

func TestHealthzAndFetchBatchWorkerPool(t *testing.T) {
	stub := stubFetcher{fn: func(_ context.Context, tgt contracts.FetchTarget) contracts.FetchBatchResult {
		return contracts.FetchBatchResult{
			CommandID:   tgt.CommandID,
			TargetType:  tgt.TargetType,
			SourceName:  tgt.SourceName,
			CompanyName: tgt.CompanyName,
			Host:        tgt.Host,
			Status:      contracts.StatusOK,
			RawFetched:  1,
		}
	}}
	d := &Dispatcher{
		atsClient:    stub,
		jsonldClient: stub,
		entClient:    stub,
		enrichClient: stub,
		probeClient:  stub,
		maxWorkers:   3,
	}
	handler := NewHandler(d, nil)

	// 1. GET /healthz
	recH := httptest.NewRecorder()
	handler.ServeHTTP(recH, httptest.NewRequest(http.MethodGet, "/healthz", nil))
	if recH.Code != http.StatusOK {
		t.Fatalf("healthz expected 200, got %d", recH.Code)
	}

	// 2. POST /v1/fetch-batch preserves target ordering across concurrent workers
	reqBody := contracts.FetchBatchRequest{
		SchemaVersion: contracts.Version,
		CommandID:     "cmd-batch",
		RunID:         "run-batch",
		Targets: []contracts.FetchTarget{
			{CommandID: "t0", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "Co0"},
			{CommandID: "t1", TargetType: contracts.TargetEnterprisePortal, SourceName: "rippling_ats", CompanyName: "Co1"},
			{CommandID: "t2", TargetType: contracts.TargetEnterprisePortal, SourceName: "sitemap_jsonld", CompanyName: "Co2"},
			{CommandID: "t3", TargetType: contracts.TargetEnrichJD, SourceName: "enrich_jd", CompanyName: "Co3"},
			{CommandID: "t4", TargetType: contracts.TargetProbeATS, SourceName: "probe_ats", CompanyName: "Co4"},
		},
	}
	b, _ := json.Marshal(reqBody)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/v1/fetch-batch", bytes.NewReader(b)))
	if rec.Code != http.StatusOK {
		t.Fatalf("fetch-batch expected 200, got %d: %s", rec.Code, rec.Body.String())
	}
	if bytes.Contains(rec.Body.Bytes(), []byte(`"postings":null`)) {
		t.Fatalf("expected non-null postings array ([]), got: %s", rec.Body.String())
	}
	var out struct {
		Results []contracts.FetchBatchResult `json:"results"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &out); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if len(out.Results) != 5 {
		t.Fatalf("expected 5 results, got %d", len(out.Results))
	}
	for i, r := range out.Results {
		if r.CommandID != reqBody.Targets[i].CommandID || r.RunID != "run-batch" {
			t.Errorf("result[%d] out of order or missing RunID: %+v", i, r)
		}
	}

	// 3. Reject unknown fields with HTTP 400
	recBad := httptest.NewRecorder()
	handler.ServeHTTP(recBad, httptest.NewRequest(http.MethodPost, "/v1/fetch-batch", bytes.NewReader([]byte(`{"oops":1}`))))
	if recBad.Code != http.StatusBadRequest {
		t.Fatalf("expected 400 for unknown field, got %d", recBad.Code)
	}

	// 4. GET /readyz reflects readiness callback while /healthz stays 200
	ready := false
	readyHandler := NewHandlerWithReadiness(d, nil, func() bool { return ready })
	recNotReady := httptest.NewRecorder()
	readyHandler.ServeHTTP(recNotReady, httptest.NewRequest(http.MethodGet, "/readyz", nil))
	if recNotReady.Code != http.StatusServiceUnavailable {
		t.Fatalf("readyz expected 503 when not ready, got %d", recNotReady.Code)
	}
	recHealth := httptest.NewRecorder()
	readyHandler.ServeHTTP(recHealth, httptest.NewRequest(http.MethodGet, "/healthz", nil))
	if recHealth.Code != http.StatusOK {
		t.Fatalf("healthz expected 200 even when not ready, got %d", recHealth.Code)
	}
	ready = true
	recReady := httptest.NewRecorder()
	readyHandler.ServeHTTP(recReady, httptest.NewRequest(http.MethodGet, "/readyz", nil))
	if recReady.Code != http.StatusOK {
		t.Fatalf("readyz expected 200 when ready, got %d", recReady.Code)
	}
}
