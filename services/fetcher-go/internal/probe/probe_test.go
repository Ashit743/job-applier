package probe

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

func TestProbeSecondaryFeedsAndRejectBadSlug(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/teamtailor":
			w.Write([]byte(`<rss><item>1</item><item>2</item></rss>`))
		case "/breezy":
			w.Write([]byte(`[{"id":"1"}]`))
		case "/redir":
			w.Header().Set("Location", "http://127.0.0.1/secret")
			w.WriteHeader(http.StatusFound)
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	c := New(func(c *Client) {
		c.skipSafe = true
		c.httpClient = &http.Client{
			Timeout: 5 * time.Second,
			CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
				return http.ErrUseLastResponse
			},
		}
		c.urlBuilder = func(_ string) []candidate {
			return []candidate{
				{"teamtailor", srv.URL + "/teamtailor"},
				{"breezy", srv.URL + "/breezy"},
				{"freshteam", srv.URL + "/redir"},
			}
		}
	})

	res := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "p1", TargetType: contracts.TargetProbeATS, CompanyName: "Acme", Slug: "acme",
	})
	if res.Status != contracts.StatusOK || len(res.Postings) != 2 || res.RawFetched != 3 {
		t.Fatalf("unexpected probe result: %+v", res)
	}

	bad := c.Fetch(context.Background(), contracts.FetchTarget{
		CommandID: "p2", TargetType: contracts.TargetProbeATS, Slug: "../evil",
	})
	if bad.ErrorType != "invalid_slug" {
		t.Fatalf("expected invalid_slug, got %+v", bad)
	}
}
