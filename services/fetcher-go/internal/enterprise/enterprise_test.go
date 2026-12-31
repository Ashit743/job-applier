package enterprise

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
)

func newTestClient(srvURL string) *Client {
	lim := limiter.New(limiter.WithSleep(func(context.Context, time.Duration) error { return nil }))
	c := New(WithHTTPClient(&http.Client{Timeout: 5 * time.Second}), WithLimiter(lim))
	c.skipSafe = true
	c.baseOverride = srvURL
	return c
}

func TestEnterpriseAdapters(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/en/search.json", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"hits":1,"jobs":[{"id_icims":"AMZ1","title":"SDE II","job_path":"/en/jobs/AMZ1/sde","normalized_location":"IND, KA, Bengaluru","description":"<p>Distributed systems</p>","posted_date":"December 20, 2026"}]}`))
	})
	mux.HandleFunc("/endpoint/careers/listings", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`[{"id":99,"title":"Backend Engineer","applyUrl":"https://atlassian.icims.com/jobs/99","locations":["Bengaluru, India"],"overview":"<p>Build APIs</p>"}]`))
	})
	mux.HandleFunc("/api/pcsx/search", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"data":{"count":1,"positions":[{"id":123,"atsJobId":456,"displayJobId":789,"name":"SWE II","positionUrl":"/careers/job/123","standardizedLocations":["Bengaluru, India"]}]}}`))
	})
	mux.HandleFunc("/api/pcsx/position_details", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"data":{"jobDescription":"<p>` + "Full Eightfold backend JD covering distributed Go systems, APIs, observability, and scale. " + `</p>"}}`))
	})
	var seenCountryIndia bool
	mux.HandleFunc("/widgets", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			SelectedFields struct {
				Country []string `json:"country"`
			} `json:"selected_fields"`
		}
		if json.NewDecoder(r.Body).Decode(&body) == nil && len(body.SelectedFields.Country) == 1 && body.SelectedFields.Country[0] == "India" {
			seenCountryIndia = true
		}
		w.Write([]byte(`{"refineSearch":{"totalHits":1,"data":{"jobs":[{"jobSeqNo":"S1","reqId":"R1","title":"Software Engineer","city":"Bengaluru","applyUrl":"https://acme.wd5.myworkdayjobs.com/job/R1","descriptionTeaser":"Teaser","ml_skills":["Go","Redis"]}]}},"jobDetail":{"data":{"job":{"description":"<p>Full Phenom description longer than teaser</p>"}}}}`))
	})
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitions", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"TotalJobsCount":1,"requisitionList":[{"Id":"OR1","Title":"Backend SWE","PrimaryLocation":"India","ShortDescriptionStr":"Short"}]}]}`))
	})
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"ExternalDescriptionStr":"<p>Based in Bengaluru building APIs</p>"}]}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()
	c := newTestClient(srv.URL)

	amz := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "a", TargetType: contracts.TargetEnterprisePortal, SourceName: "amazon_jobs", CompanyName: "Amazon", Host: "www.amazon.jobs"})
	if amz.Status != contracts.StatusOK || len(amz.Postings) != 1 || amz.Postings[0].DatePosted == nil {
		t.Fatalf("amazon failed: %+v", amz)
	}
	atl := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "b", TargetType: contracts.TargetEnterprisePortal, SourceName: "atlassian_careers", CompanyName: "Atlassian", Host: "www.atlassian.com"})
	if atl.Status != contracts.StatusOK || len(atl.Postings) != 1 || atl.Postings[0].ATSType != "icims" {
		t.Fatalf("atlassian failed: %+v", atl)
	}
	ef := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "c", TargetType: contracts.TargetEnterprisePortal, SourceName: "eightfold_pcsx", CompanyName: "Kraft Heinz", Host: "jobs.kraftheinz.com", Domain: "kraftheinz.com"})
	if ef.Status != contracts.StatusOK || len(ef.Postings) != 1 || len(ef.Postings[0].JDRaw) < 80 {
		t.Fatalf("eightfold failed: %+v", ef)
	}
	ph := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "d", TargetType: contracts.TargetEnterprisePortal, SourceName: "phenom_official", CompanyName: "Cisco", Host: "careers.cisco.com"})
	if ph.Status != contracts.StatusOK || len(ph.Postings) != 1 || ph.Postings[0].ATSType != "workday" {
		t.Fatalf("phenom failed: %+v", ph)
	}
	phIn := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "d2", TargetType: contracts.TargetEnterprisePortal, SourceName: "phenom_official", CompanyName: "Mastercard", Host: "careers.mastercard.com", Domain: "country:India"})
	if phIn.Status != contracts.StatusOK || !seenCountryIndia {
		t.Fatalf("phenom country:India filter not applied: seen=%v res=%+v", seenCountryIndia, phIn)
	}
	orc := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "e", TargetType: contracts.TargetEnterprisePortal, SourceName: "oracle_cloud", CompanyName: "Nokia", Host: "fa.oraclecloud.com", Slug: "CX_1"})
	if orc.Status != contracts.StatusOK || len(orc.Postings) != 1 {
		t.Fatalf("oracle_cloud failed: %+v", orc)
	}
}

func TestEightfoldJitterClampingDetailSleepAndDatePosted(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/pcsx/search", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("start") == "0" {
			var items string
			for i := 1; i <= 10; i++ {
				if i > 1 {
					items += ","
				}
				switch i {
				case 1:
					items += `{"id":1,"name":"Role 1","postedTs":1735171200,"standardizedLocations":["Bengaluru, India"]}`
				case 2:
					items += `{"id":2,"name":"Role 2","postedTs":1735171200000,"standardizedLocations":["Bengaluru, India"]}`
				case 3:
					items += `{"id":3,"name":"Role 3","creationTs":"2026-12-20T09:30:00Z","standardizedLocations":["Bengaluru, India"]}`
				default:
					items += fmt.Sprintf(`{"id":%d,"name":"Role %d","standardizedLocations":["Remote US"]}`, i, i)
				}
			}
			w.Write([]byte(`{"data":{"count":11,"positions":[` + items + `]}}`))
			return
		}
		w.Write([]byte(`{"data":{"count":11,"positions":[{"id":11,"name":"Role 11","postedTs":"1735257600","standardizedLocations":["Bengaluru, India"]}]}}`))
	})
	mux.HandleFunc("/api/pcsx/position_details", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"data":{"jobDescription":"<p>Backend Go systems role covering distributed services, APIs, observability, and high reliability.</p>"}}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()

	var sleeps []time.Duration
	type jitterCall struct{ min, max time.Duration }
	var jitterCalls []jitterCall
	lim := limiter.New(limiter.WithSleep(func(context.Context, time.Duration) error { return nil }))
	c := New(
		WithHTTPClient(&http.Client{Timeout: 5 * time.Second}),
		WithLimiter(lim),
		WithJitterFunc(func(min, max time.Duration) time.Duration {
			jitterCalls = append(jitterCalls, jitterCall{min: min, max: max})
			return min
		}),
		WithSleep(func(_ context.Context, d time.Duration) error {
			sleeps = append(sleeps, d)
			return nil
		}),
	)
	c.skipSafe = true
	c.baseOverride = srv.URL

	res := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID:            "ef-jitter",
		TargetType:           contracts.TargetEnterprisePortal,
		SourceName:           "eightfold_pcsx",
		CompanyName:          "PayPal",
		Host:                 "paypal.eightfold.ai",
		Domain:               "paypal.com",
		MaxPages:             3,
		EightfoldJitterMinMS: 500,  // below 2500ms floor -> must clamp
		EightfoldJitterMaxMS: 1200, // below clamped min -> must default to 4500ms
	})
	if res.Status != contracts.StatusOK {
		t.Fatalf("eightfold failed: %+v", res)
	}
	if len(jitterCalls) != 4 {
		t.Fatalf("expected 4 jitter calls (1 page + 3 detail), got %v", jitterCalls)
	}
	if jitterCalls[0].min != 2500*time.Millisecond || jitterCalls[0].max != 4500*time.Millisecond {
		t.Fatalf("expected clamped page jitter bounds [2500ms, 4500ms], got [%v, %v]", jitterCalls[0].min, jitterCalls[0].max)
	}
	for i := 1; i < len(jitterCalls); i++ {
		if jitterCalls[i].min != 1500*time.Millisecond || jitterCalls[i].max != 3000*time.Millisecond {
			t.Fatalf("expected detail jitter bounds [1500ms, 3000ms] at index %d, got [%v, %v]", i, jitterCalls[i].min, jitterCalls[i].max)
		}
	}
	// Expect 1 page jitter (2500ms) + 3 inter-detail jittered sleeps (1500ms each for 4 Bengaluru postings).
	if len(sleeps) != 4 {
		t.Fatalf("expected 4 sleeps (1 page + 3 detail), got %v", sleeps)
	}
	if sleeps[0] != 2500*time.Millisecond {
		t.Fatalf("expected page jitter 2500ms, got %v", sleeps[0])
	}
	for i := 1; i < len(sleeps); i++ {
		if sleeps[i] != 1500*time.Millisecond {
			t.Fatalf("expected detail sleep 1500ms at index %d, got %v", i, sleeps[i])
		}
	}

	if len(res.Postings) != 4 {
		t.Fatalf("expected 4 Bengaluru postings, got %d", len(res.Postings))
	}
	wantSec := time.Unix(1735171200, 0).UTC()
	wantISO := time.Date(2026, 12, 20, 9, 30, 0, 0, time.UTC)
	wantStr := time.Unix(1735257600, 0).UTC()
	if res.Postings[0].DatePosted == nil || !res.Postings[0].DatePosted.Equal(wantSec) {
		t.Errorf("unix seconds DatePosted = %v, want %v", res.Postings[0].DatePosted, wantSec)
	}
	if res.Postings[1].DatePosted == nil || !res.Postings[1].DatePosted.Equal(wantSec) {
		t.Errorf("unix ms DatePosted = %v, want %v", res.Postings[1].DatePosted, wantSec)
	}
	if res.Postings[2].DatePosted == nil || !res.Postings[2].DatePosted.Equal(wantISO) {
		t.Errorf("ISO creationTs DatePosted = %v, want %v", res.Postings[2].DatePosted, wantISO)
	}
	if res.Postings[3].DatePosted == nil || !res.Postings[3].DatePosted.Equal(wantStr) {
		t.Errorf("string unix DatePosted = %v, want %v", res.Postings[3].DatePosted, wantStr)
	}
}

func TestEnterprisePoliteSleepsAndCancel(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/en/search.json", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("offset") == "0" {
			w.Write([]byte(`{"hits":101,"jobs":[{"id":"A1","title":"SDE","job_path":"/en/jobs/A1"}]}`))
			return
		}
		w.Write([]byte(`{"hits":101,"jobs":[{"id":"A2","title":"SDE 2","job_path":"/en/jobs/A2"}]}`))
	})
	mux.HandleFunc("/widgets", func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			DDOKey string `json:"ddoKey"`
			From   int    `json:"from"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		if body.DDOKey == "jobDetail" {
			w.Write([]byte(`{"jobDetail":{"data":{"job":{"description":"<p>Full Phenom JD</p>"}}}}`))
			return
		}
		if body.From == 0 {
			w.Write([]byte(`{"refineSearch":{"totalHits":2,"data":{"jobs":[{"jobSeqNo":"P1","title":"SWE","city":"Bengaluru"},{"jobSeqNo":"P2","title":"SWE 2","city":"Bengaluru"}]}}}`))
			return
		}
		w.Write([]byte(`{"refineSearch":{"totalHits":2,"data":{"jobs":[]}}}`))
	})
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitions", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"TotalJobsCount":2,"requisitionList":[{"Id":"O1","Title":"SWE 1","PrimaryLocation":"Bengaluru, India"},{"Id":"O2","Title":"SWE 2","PrimaryLocation":"Bengaluru, India"}]}]}`))
	})
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"ExternalDescriptionStr":"<p>Bengaluru backend role</p>"}]}`))
	})

	srv := httptest.NewServer(mux)
	defer srv.Close()

	var sleeps []time.Duration
	lim := limiter.New(limiter.WithSleep(func(context.Context, time.Duration) error { return nil }))
	c := New(
		WithHTTPClient(&http.Client{Timeout: 5 * time.Second}),
		WithLimiter(lim),
		WithSleep(func(_ context.Context, d time.Duration) error {
			sleeps = append(sleeps, d)
			return nil
		}),
	)
	c.skipSafe = true
	c.baseOverride = srv.URL

	amz := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "a", TargetType: contracts.TargetEnterprisePortal, SourceName: "amazon_jobs", CompanyName: "Amazon", Host: "www.amazon.jobs", MaxPages: 2})
	if amz.Status != contracts.StatusOK || len(sleeps) != 1 || sleeps[0] != 200*time.Millisecond {
		t.Fatalf("amazon polite page sleep failed: status=%s sleeps=%v", amz.Status, sleeps)
	}

	sleeps = nil
	ph := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "p", TargetType: contracts.TargetEnterprisePortal, SourceName: "phenom_official", CompanyName: "Cisco", Host: "careers.cisco.com", MaxPages: 2})
	if ph.Status != contracts.StatusOK || len(sleeps) != 1 || sleeps[0] != 200*time.Millisecond {
		t.Fatalf("phenom polite detail sleep failed: status=%s sleeps=%v", ph.Status, sleeps)
	}

	sleeps = nil
	orc := c.Fetch(context.Background(), contracts.FetchTarget{CommandID: "o", TargetType: contracts.TargetEnterprisePortal, SourceName: "oracle_cloud", CompanyName: "Nokia", Host: "fa.oraclecloud.com", Slug: "CX_1", MaxPages: 2})
	if orc.Status != contracts.StatusOK || len(sleeps) != 1 || sleeps[0] != 200*time.Millisecond {
		t.Fatalf("oracle polite detail sleep failed: status=%s sleeps=%v", orc.Status, sleeps)
	}

	// Context cancellation during sleep aborts cleanly.
	cancelClient := New(
		WithHTTPClient(&http.Client{Timeout: 5 * time.Second}),
		WithLimiter(lim),
		WithSleep(func(context.Context, time.Duration) error { return context.Canceled }),
	)
	cancelClient.skipSafe = true
	cancelClient.baseOverride = srv.URL
	cancelled := cancelClient.Fetch(context.Background(), contracts.FetchTarget{CommandID: "ac", TargetType: contracts.TargetEnterprisePortal, SourceName: "amazon_jobs", CompanyName: "Amazon", Host: "www.amazon.jobs", MaxPages: 2})
	if cancelled.Status != contracts.StatusError || cancelled.ErrorType != "cancelled" {
		t.Fatalf("expected cancelled on sleep abort, got %+v", cancelled)
	}
}

func TestLocationStrictnessNoBoilerplateLeak(t *testing.T) {
	if looksBengaluru("India") || looksBengaluru("Karnataka, India") {
		t.Fatal("looksBengaluru must not alias bare India/Karnataka into Bengaluru")
	}
	if !looksBengaluru("Bengaluru, India") || !looksBengaluru("Whitefield") {
		t.Fatal("looksBengaluru must match Bengaluru and BLR neighborhoods")
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitions", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"TotalJobsCount":2,"requisitionList":[` +
			`{"Id":"HYD1","Title":"SWE Hyd","PrimaryLocation":"Hyderabad, India","ShortDescriptionStr":"Teams across Bengaluru, Hyderabad, and Pune."},` +
			`{"Id":"IND1","Title":"SWE Ind","PrimaryLocation":"India","ShortDescriptionStr":"Short"}` +
			`]}]}`))
	})
	mux.HandleFunc("/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails", func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte(`{"items":[{"ExternalDescriptionStr":"<p>Role based in Bengaluru building services</p>"}]}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	c := newTestClient(srv.URL)
	res := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "loc", TargetType: contracts.TargetEnterprisePortal,
		SourceName: "oracle_cloud", CompanyName: "Nokia", Host: "fa.oraclecloud.com", Slug: "CX_1",
	})
	if res.Status != contracts.StatusOK || len(res.Postings) != 1 || res.Postings[0].ExternalID != "IND1" {
		t.Fatalf("expected only IND1 (not HYD1 boilerplate leak), got status=%s postings=%+v", res.Status, res.Postings)
	}
}
