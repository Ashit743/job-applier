package ats

import (
	"context"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

func newTestClient(srvURL string) *Client {
	c := New(
		WithHTTPClient(&http.Client{Timeout: 5 * time.Second}),
		WithEndpoints(Endpoints{
			GreenhouseBase: srvURL,
			LeverBase:      srvURL,
			AshbyBase:      srvURL,
		}),
	)
	c.skipSafe = true // unit-test-only flag for local httptest.NewServer
	return c
}

func TestFetchGreenhouseLeverAshby(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/boards/acme/jobs", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("content") != "true" {
			t.Errorf("expected content=true query param")
		}
		w.Write([]byte(`{
			"jobs": [{
				"id": 98765,
				"title": " Backend Engineer II ",
				"absolute_url": "https://boards.greenhouse.io/acme/jobs/98765",
				"location": {"name": "Bengaluru, India"},
				"content": "&lt;p&gt;Build &lt;b&gt;Go&lt;/b&gt; APIs&lt;/p&gt;",
				"updated_at": "2026-12-26T10:00:00Z"
			}]
		}`))
	})
	mux.HandleFunc("/v0/postings/levco", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("mode") != "json" {
			t.Errorf("expected mode=json query param")
		}
		w.Write([]byte(`[{
			"id": "lv-1",
			"text": "Platform SWE",
			"hostedUrl": "https://jobs.lever.co/levco/lv-1",
			"applyUrl": "https://jobs.lever.co/levco/lv-1/apply",
			"workplaceType": "hybrid",
			"descriptionPlain": "Distributed systems",
			"additionalPlain": "On-call rotation",
			"createdAt": 1766707200000,
			"categories": {"location": "Bengaluru"}
		}]`))
	})
	mux.HandleFunc("/posting-api/job-board/ashco", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{
			"jobs": [
				{"id": "hidden", "isListed": false, "jobUrl": "https://jobs.ashbyhq.com/ashco/hidden"},
				{
					"id": "as-1",
					"title": "Senior Backend Engineer",
					"isListed": true,
					"isRemote": true,
					"location": "India",
					"descriptionPlain": "TypeScript & Go",
					"jobUrl": "https://jobs.ashbyhq.com/ashco/as-1",
					"publishedAt": "2026-12-25T08:00:00Z",
					"compensation": {"compensationTierSummary": "INR 35L - 50L"}
				}
			]
		}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()
	client := newTestClient(srv.URL)

	// Compile-time check that *Client satisfies the implicit Fetcher interface.
	var _ Fetcher = client

	gh := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c1", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "Acme", Slug: "acme",
	})
	if gh.Status != contracts.StatusOK || len(gh.Postings) != 1 {
		t.Fatalf("greenhouse failed: %+v", gh)
	}
	if gh.Postings[0].ExternalID != "98765" || gh.Postings[0].Title != "Backend Engineer II" {
		t.Errorf("unexpected greenhouse posting: %+v", gh.Postings[0])
	}
	if gh.Postings[0].JDRaw != "Build Go APIs" {
		t.Errorf("expected stripped HTML JD, got %q", gh.Postings[0].JDRaw)
	}

	lv := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c2", TargetType: contracts.TargetATSBoard, SourceName: "lever", CompanyName: "LevCo", Slug: "levco",
	})
	if lv.Status != contracts.StatusOK || len(lv.Postings) != 1 {
		t.Fatalf("lever failed: %+v", lv)
	}
	if lv.Postings[0].WorkMode != "hybrid" || lv.Postings[0].DatePosted == nil {
		t.Errorf("unexpected lever fields: %+v", lv.Postings[0])
	}
	if lv.Postings[0].JDRaw != "Distributed systems\n\nOn-call rotation" {
		t.Errorf("unexpected lever JD: %q", lv.Postings[0].JDRaw)
	}

	as := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c3", TargetType: contracts.TargetATSBoard, SourceName: "ashby", CompanyName: "AshCo", Slug: "ashco",
	})
	if as.Status != contracts.StatusOK || len(as.Postings) != 1 {
		t.Fatalf("ashby failed (expected unlisted skipped): %+v", as)
	}
	if as.Postings[0].WorkMode != "remote" || as.Postings[0].SalaryText != "INR 35L - 50L" {
		t.Errorf("unexpected ashby fields: %+v", as.Postings[0])
	}
}

func TestCooldown429AndInvalidSlug(t *testing.T) {
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	defer srv.Close()
	client := newTestClient(srv.URL)

	// 1. Active cooldown skips network completely
	cd := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID:       "c-cd",
		TargetType:      contracts.TargetATSBoard,
		SourceName:      "greenhouse",
		CompanyName:     "CoolCo",
		Host:            "boards-api.greenhouse.io",
		Slug:            "coolco",
		ActiveCooldowns: map[string]string{"boards-api.greenhouse.io": "until 2026-12-27T12:00:00Z"},
	})
	if cd.Status != contracts.StatusCooldown || hits.Load() != 0 {
		t.Fatalf("expected cooldown with 0 hits, got status=%s hits=%d", cd.Status, hits.Load())
	}

	// 2. HTTP 429 reports StatusRateLimited + CooldownCode=429
	rl := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-rl", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "HotCo", Slug: "hotco",
	})
	if rl.Status != contracts.StatusRateLimited || rl.CooldownCode == nil || *rl.CooldownCode != 429 {
		t.Fatalf("expected 429 rate limited, got %+v", rl)
	}

	// 3. Invalid slug rejected before HTTP
	before := hits.Load()
	bad := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-bad", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "Bad", Slug: "../admin",
	})
	if bad.Status != contracts.StatusError || bad.ErrorType != "invalid_target" || hits.Load() != before {
		t.Fatalf("expected invalid_target with 0 new hits, got %+v", bad)
	}
}
