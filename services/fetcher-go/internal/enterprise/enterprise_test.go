package enterprise

import (
	"context"
	"encoding/json"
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
