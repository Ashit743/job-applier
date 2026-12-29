package ats

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

func newTestClient(srvURL string) *Client {
	c := New(
		WithHTTPClient(&http.Client{Timeout: 5 * time.Second}),
		WithEndpoints(Endpoints{
			GreenhouseBase:      srvURL,
			LeverBase:           srvURL,
			AshbyBase:           srvURL,
			SmartRecruitersBase: srvURL,
			WorkableBase:        srvURL,
			RecruiteeHostFmt:    srvURL,
			RipplingBase:        srvURL,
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

func TestFetchSmartRecruitersWorkableRecruiteeRippling(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/companies/srco/postings", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("offset") == "0" {
			w.Write([]byte(`{"totalFound": 2, "content": [{"id":"sr1","name":"Backend SWE","releasedDate":"2026-12-20T00:00:00Z","location":{"city":"Bengaluru","country":"IN","hybrid":true}}]}`))
			return
		}
		w.Write([]byte(`{"totalFound": 2, "content": [{"id":"sr2","name":"NYC Role","location":{"city":"New York","country":"US"}}]}`))
	})
	mux.HandleFunc("/v1/companies/srco/postings/sr1", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"postingUrl":"https://jobs.smartrecruiters.com/srco/sr1","applyUrl":"https://jobs.smartrecruiters.com/srco/sr1/apply","jobAd":{"sections":{"jobDescription":{"text":"<p>Go services</p>"}}}}`))
	})
	mux.HandleFunc("/api/v1/widget/accounts/wkco", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"jobs":[{"shortcode":"WK1","title":"API Engineer","city":"Bengaluru","country":"India","telecommuting":true,"url":"https://apply.workable.com/wkco/j/WK1","description":"<p>Node & Go</p>","published_on":"2026-12-22"}]}`))
	})
	mux.HandleFunc("/api/offers/", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"offers":[{"id":77,"title":"Platform Engineer","city":"Bengaluru","country":"India","careers_url":"https://rc.recruitee.com/o/plat","description":"<p>Kafka</p>","requirements":"<p>3+ years</p>","hybrid":true,"salary":{"currency":"INR","min":3000000,"max":4200000},"published_at":"2026-12-21T12:00:00Z"}]}`))
	})
	mux.HandleFunc("/platform/api/ats/v1/board/ripco/jobs", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`[{"uuid":"u-1","name":"SDE II Backend","url":"https://ats.rippling.com/ripco/jobs/u-1","workLocation":{"label":"Bengaluru, India"}},{"uuid":"u-2","name":"SF Eng","workLocation":{"label":"San Francisco, CA"}}]`))
	})
	mux.HandleFunc("/platform/api/ats/v1/board/ripco/jobs/u-1", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"createdOn":"2026-12-24T00:00:00Z","description":{"role":"<p>Distributed APIs</p>","company":"<p>RipCo</p>"}}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()
	client := newTestClient(srv.URL)

	sr := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-sr", TargetType: contracts.TargetATSBoard, SourceName: "smartrecruiters", CompanyName: "SRCo", Slug: "srco", MaxPages: 5,
	})
	if sr.Status != contracts.StatusOK || len(sr.Postings) != 2 || sr.Postings[0].JDRaw != "Go services" {
		t.Fatalf("smartrecruiters failed: %+v", sr)
	}

	wk := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-wk", TargetType: contracts.TargetATSBoard, SourceName: "workable", CompanyName: "WKCo", Slug: "wkco",
	})
	if wk.Status != contracts.StatusOK || len(wk.Postings) != 1 || wk.Postings[0].WorkMode != "remote" {
		t.Fatalf("workable failed: %+v", wk)
	}

	rc := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-rc", TargetType: contracts.TargetATSBoard, SourceName: "recruitee", CompanyName: "RCCo", Slug: "rc",
	})
	if rc.Status != contracts.StatusOK || len(rc.Postings) != 1 || rc.Postings[0].SalaryText != "INR 3000000-4200000" {
		t.Fatalf("recruitee failed: %+v", rc)
	}

	rp := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-rp", TargetType: contracts.TargetEnterprisePortal, SourceName: "rippling_ats", CompanyName: "RipCo", Slug: "ripco",
	})
	if rp.Status != contracts.StatusOK || len(rp.Postings) != 1 || rp.Postings[0].JDRaw != "Distributed APIs\n\nRipCo" {
		t.Fatalf("rippling failed: %+v", rp)
	}
}

func TestCooldown429AndInvalidSlug(t *testing.T) {
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		w.Header().Set("Retry-After", "7200")
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	defer srv.Close()
	client := newTestClient(srv.URL)

	// 1. Active cooldown keyed by actual apiURL host skips network even with untrusted target.Host override.
	cd := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID:       "c-cd",
		TargetType:      contracts.TargetATSBoard,
		SourceName:      "greenhouse",
		CompanyName:     "CoolCo",
		Host:            "evil-override.example",
		Slug:            "coolco",
		ActiveCooldowns: map[string]string{"127.0.0.1": "until 2026-12-27T12:00:00Z"},
	})
	if cd.Status != contracts.StatusCooldown || cd.Host != "127.0.0.1" || hits.Load() != 0 {
		t.Fatalf("expected cooldown on apiURL host 127.0.0.1 with 0 hits, got status=%s host=%s hits=%d", cd.Status, cd.Host, hits.Load())
	}

	// 2. HTTP 429 reports StatusRateLimited + CooldownCode=429 + Retry-After -> 2h, with ZERO retries.
	rl := client.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "c-rl", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "HotCo", Slug: "hotco",
	})
	if rl.Status != contracts.StatusRateLimited || rl.CooldownCode == nil || *rl.CooldownCode != 429 || rl.CooldownHours != 2 || hits.Load() != 1 {
		t.Fatalf("expected 429 rate limited (2h, 1 hit), got %+v hits=%d", rl, hits.Load())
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

func TestInferWorkModeParity(t *testing.T) {
	cases := []struct {
		loc  string
		jd   string
		want string
	}{
		{"Remote - India", "Full time in-office role", "remote"},
		{"Bengaluru, Hybrid", "Remote options", "hybrid"},
		{"Bengaluru, India", "We expect 3 days a week in office at our campus.", "hybrid"},
		{"Bengaluru, India", "Experience with remote debugging and remote procedure calls.", "unknown"},
		{"Bengaluru, India", "This is a work from office role.", "onsite"},
		{"Bengaluru, India", "Remote option is not available.", "unknown"},
	}
	for _, tc := range cases {
		if got := InferWorkMode(tc.loc, tc.jd); got != tc.want {
			t.Fatalf("InferWorkMode(%q, %q) = %q, want %q", tc.loc, tc.jd, got, tc.want)
		}
	}
}

func TestTransient502_503_504SingleRetry(t *testing.T) {
	for _, code := range []int{http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout} {
		t.Run(http.StatusText(code), func(t *testing.T) {
			var hits atomic.Int32
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				if hits.Add(1) == 1 {
					w.WriteHeader(code)
					return
				}
				w.Write([]byte(`{"jobs":[{"id":1,"title":"SWE","absolute_url":"https://boards.greenhouse.io/x/jobs/1"}]}`))
			}))
			defer srv.Close()

			var sleeps int
			c := newTestClient(srv.URL)
			c.sleepFn = func(context.Context, time.Duration) error {
				sleeps++
				return nil
			}
			res := c.Fetch(context.Background(), contracts.FetchTarget{
				CommandID: "r1", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "Co", Slug: "co",
			})
			if res.Status != contracts.StatusOK || len(res.Postings) != 1 || hits.Load() != 2 || sleeps != 1 {
				t.Fatalf("expected 1 retry succeeding for %d, got status=%s postings=%d hits=%d sleeps=%d", code, res.Status, len(res.Postings), hits.Load(), sleeps)
			}
		})
	}

	// Persistent 503 stops after exactly 1 retry (2 total hits).
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		hits.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer srv.Close()
	c := newTestClient(srv.URL)
	c.sleepFn = func(context.Context, time.Duration) error { return nil }
	res := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "r2", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", CompanyName: "Co", Slug: "co",
	})
	if res.Status != contracts.StatusError || hits.Load() != 2 {
		t.Fatalf("expected bounded 2 hits on persistent 503, got status=%s hits=%d", res.Status, hits.Load())
	}
}

func TestDetailBudgetPrioritizationSleepAnd429(t *testing.T) {
	// 1. SmartRecruiters: 25 bare-India rows before 1 BLR row -> BLR row must be fetched first,
	//    total detail calls capped at 25 with 24 x 150ms sleeps.
	var mu sync.Mutex
	var detIDs []string
	var listItems []string
	for i := 0; i < 25; i++ {
		listItems = append(listItems, fmt.Sprintf(`{"id":"ind-%d","name":"Eng %d","location":{"fullLocation":"India"}}`, i, i))
	}
	listItems = append(listItems, `{"id":"blr-1","name":"BLR Eng","location":{"fullLocation":"Bengaluru, India"}}`)

	mux := http.NewServeMux()
	mux.HandleFunc("/v1/companies/srpri/postings", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(fmt.Sprintf(`{"totalFound":26,"content":[%s]}`, strings.Join(listItems, ","))))
	})
	mux.HandleFunc("/v1/companies/srpri/postings/", func(w http.ResponseWriter, r *http.Request) {
		id := strings.TrimPrefix(r.URL.Path, "/v1/companies/srpri/postings/")
		mu.Lock()
		detIDs = append(detIDs, id)
		mu.Unlock()
		w.Write([]byte(`{"jobAd":{"sections":{"jobDescription":{"text":"<p>Backend JD</p>"}}}}`))
	})
	mux.HandleFunc("/v1/companies/sr429/postings", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"totalFound":2,"content":[{"id":"b1","name":"Eng 1","location":{"fullLocation":"Bengaluru, India"}},{"id":"b2","name":"Eng 2","location":{"fullLocation":"Bengaluru, India"}}]}`))
	})
	mux.HandleFunc("/v1/companies/sr429/postings/", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Retry-After", "7200")
		w.WriteHeader(http.StatusTooManyRequests)
	})
	mux.HandleFunc("/platform/api/ats/v1/board/rp429/jobs", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`[{"uuid":"hyd-1","name":"Hyd Eng","workLocation":{"label":"Hyderabad, India"}},{"uuid":"blr-1","name":"BLR Eng","workLocation":{"label":"Bengaluru, India"}}]`))
	})
	var rpDetHits atomic.Int32
	mux.HandleFunc("/platform/api/ats/v1/board/rp429/jobs/", func(w http.ResponseWriter, r *http.Request) {
		rpDetHits.Add(1)
		if strings.HasSuffix(r.URL.Path, "/hyd-1") {
			t.Errorf("Hyderabad Rippling job should have been filtered out")
		}
		w.Header().Set("Retry-After", "3600")
		w.WriteHeader(http.StatusTooManyRequests)
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()

	var sleeps []time.Duration
	c := newTestClient(srv.URL)
	c.sleepFn = func(_ context.Context, d time.Duration) error {
		sleeps = append(sleeps, d)
		return nil
	}

	sr := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "sr-pri", TargetType: contracts.TargetATSBoard, SourceName: "smartrecruiters", CompanyName: "SRPri", Slug: "srpri", MaxPages: 1,
	})
	if sr.Status != contracts.StatusOK || len(detIDs) != 25 || detIDs[0] != "blr-1" || len(sleeps) != 24 || sleeps[0] != 150*time.Millisecond {
		t.Fatalf("smartrecruiters budget/priority/sleep mismatch: status=%s count=%d first=%v sleeps=%d", sr.Status, len(detIDs), detIDs[:min(1, len(detIDs))], len(sleeps))
	}

	sr429 := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "sr-429", TargetType: contracts.TargetATSBoard, SourceName: "smartrecruiters", CompanyName: "SR429", Slug: "sr429", MaxPages: 1,
	})
	if sr429.Status != contracts.StatusRateLimited || sr429.CooldownCode == nil || *sr429.CooldownCode != 429 || sr429.CooldownHours != 2 {
		t.Fatalf("expected SmartRecruiters detail 429 to surface cooldown, got %+v", sr429)
	}

	rp429 := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "rp-429", TargetType: contracts.TargetEnterprisePortal, SourceName: "rippling_ats", CompanyName: "RP429", Slug: "rp429",
	})
	if rp429.Status != contracts.StatusRateLimited || rp429.CooldownCode == nil || *rp429.CooldownCode != 429 || rpDetHits.Load() != 1 {
		t.Fatalf("expected Rippling detail 429 to surface cooldown with 1 hit, got %+v hits=%d", rp429, rpDetHits.Load())
	}
}
