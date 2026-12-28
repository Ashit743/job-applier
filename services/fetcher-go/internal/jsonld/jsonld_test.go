package jsonld

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

func TestParseJobPostingJSONLDGraph(t *testing.T) {
	html := `<html><head><script type="application/ld+json">
	{
		"@context": "https://schema.org",
		"@graph": [{
			"@type": ["JobPosting"],
			"title": "Backend Engineer II",
			"description": "<p>Build distributed systems in Go.</p>",
			"datePosted": "2026-12-20",
			"jobLocationType": "TELECOMMUTE",
			"hiringOrganization": {"name": "GraphCo"},
			"jobLocation": {"address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}},
			"baseSalary": {"currency": "INR", "value": {"minValue": 2800000, "maxValue": 4000000, "unitText": "YEAR"}},
			"identifier": {"value": "REQ-42"}
		}]
	}
	</script></head></html>`

	got := ParseJobPostingJSONLD(html, "https://jobs.example/job/42", "Fallback")
	if len(got) != 1 {
		t.Fatalf("expected 1 posting, got %d", len(got))
	}
	p := got[0]
	if p.CompanyName != "GraphCo" || p.ExternalID != "REQ-42" || p.WorkMode != "remote" {
		t.Errorf("unexpected posting fields: %+v", p)
	}
	if p.SalaryText != "INR 2800000-4000000 YEAR" || p.JDRaw != "Build distributed systems in Go." {
		t.Errorf("unexpected salary/JD: %+v", p)
	}
}

func TestFetchSitemap304AndKnownURLSkip(t *testing.T) {
	var mode atomic.Int32
	var fetchedJob1, fetchedJob2 atomic.Int32
	var srvURL string

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/sitemap.xml":
			if mode.Load() == 0 {
				if r.Header.Get("If-None-Match") != `"v1"` {
					t.Errorf("expected If-None-Match header, got %q", r.Header.Get("If-None-Match"))
				}
				w.WriteHeader(http.StatusNotModified)
				return
			}
			w.Header().Set("ETag", `"v2"`)
			w.Header().Set("Last-Modified", "Sun, 27 Dec 2026 02:00:00 GMT")
			w.Write([]byte(`<urlset>` +
				`<url><loc>` + srvURL + `/job/bengaluru-software-engineer-1</loc></url>` +
				`<url><loc>` + srvURL + `/job/bengaluru-backend-engineer-2</loc></url>` +
				`</urlset>`))
		case "/job/bengaluru-software-engineer-1":
			fetchedJob1.Add(1)
			w.WriteHeader(http.StatusOK)
		case "/job/bengaluru-backend-engineer-2":
			fetchedJob2.Add(1)
			w.Write([]byte(`<html><script type="application/ld+json">{"@type":"JobPosting","title":"Backend Engineer","description":"<p>Go</p>"}</script></html>`))
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()
	srvURL = srv.URL

	c := New(WithHTTPClient(&http.Client{Timeout: 5 * time.Second}))
	c.skipSafe = true

	// 1. 304 Not Modified
	res304 := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "sm-1", TargetType: contracts.TargetSitemapJSONLD, CompanyName: "Optum", URL: srvURL + "/sitemap.xml", ETag: `"v1"`,
	})
	if res304.Status != contracts.StatusNotModified {
		t.Fatalf("expected not_modified, got %+v", res304)
	}

	// 2. 200 skips known_urls and returns NewETag
	mode.Store(1)
	res200 := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID:   "sm-2",
		TargetType:  contracts.TargetSitemapJSONLD,
		CompanyName: "Optum",
		URL:         srvURL + "/sitemap.xml",
		KnownURLs:   []string{srvURL + "/job/bengaluru-software-engineer-1"},
		MaxPages:    5,
	})
	if res200.Status != contracts.StatusOK || res200.NewETag != `"v2"` || !strings.Contains(res200.NewLastModified, "2026") {
		t.Fatalf("unexpected 200 result: %+v", res200)
	}
	if fetchedJob1.Load() != 0 || fetchedJob2.Load() != 1 {
		t.Fatalf("expected job1 skipped (0) and job2 fetched (1), got %d / %d", fetchedJob1.Load(), fetchedJob2.Load())
	}
	if len(res200.Postings) != 1 || res200.Postings[0].Title != "Backend Engineer" {
		t.Fatalf("unexpected postings: %+v", res200.Postings)
	}
}
