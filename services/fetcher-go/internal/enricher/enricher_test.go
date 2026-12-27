package enricher

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

func TestEnricherBlocksRestrictedAndExtractsJSONLDAndClosed(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/live":
			w.Write([]byte(`<html><script type="application/ld+json">{"@type":"JobPosting","title":"SWE","description":"<p>Go backend</p>"}</script></html>`))
		case "/closed":
			w.Write([]byte(`<html><body>Sorry, this position is closed.</body></html>`))
		case "/gone":
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	// Production client refuses LinkedIn immediately without touching network.
	prod := New()
	blocked := prod.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "e0", TargetType: contracts.TargetEnrichJD, SourceName: "enrich_jd", URL: "https://www.linkedin.com/jobs/view/1",
	})
	if blocked.ErrorType != "blocked_host" {
		t.Fatalf("expected blocked_host, got %+v", blocked)
	}

	c := New(WithHTTPClient(&http.Client{Timeout: 5 * time.Second}))
	c.skipSafe = true

	live := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "e1", TargetType: contracts.TargetEnrichJD, SourceName: "enrich_jd", CompanyName: "Acme", URL: srv.URL + "/live",
	})
	if live.Status != contracts.StatusOK || len(live.Postings) != 1 || live.Postings[0].JDRaw != "Go backend" {
		t.Fatalf("expected enriched JD, got %+v", live)
	}

	closed := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "e2", TargetType: contracts.TargetLivenessCheck, SourceName: "liveness_check", URL: srv.URL + "/closed",
	})
	if closed.ErrorType != "closed_404" {
		t.Fatalf("expected closed_404 phrase detection, got %+v", closed)
	}

	gone := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "e3", TargetType: contracts.TargetLivenessCheck, SourceName: "liveness_check", URL: srv.URL + "/gone",
	})
	if gone.ErrorType != "closed_404" {
		t.Fatalf("expected closed_404 on 404, got %+v", gone)
	}
}
