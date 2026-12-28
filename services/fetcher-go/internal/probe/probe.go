// Package probe mirrors Python's ats_discovery.probe_secondary_ats_slug()
// with zero redirects allowed and full SSRF/NEVER_FETCH_HOSTS enforcement.
package probe

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/ats"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

var secondarySlugRe = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{1,60}$`)

type candidate struct {
	ats string
	url string
}

type Client struct {
	httpClient *http.Client
	urlBuilder func(slug string) []candidate
	skipSafe   bool
}

func defaultCandidates(s string) []candidate {
	return []candidate{
		{"freshteam", fmt.Sprintf("https://%s.freshteam.com/api/job_postings", s)},
		{"breezy", fmt.Sprintf("https://%s.breezy.hr/json", s)},
		{"personio", fmt.Sprintf("https://%s.jobs.personio.de/xml", s)},
		{"teamtailor", fmt.Sprintf("https://%s.teamtailor.com/jobs.rss", s)},
		{"bamboohr", fmt.Sprintf("https://%s.bamboohr.com/careers/list", s)},
	}
}

func New(opts ...func(*Client)) *Client {
	c := &Client{
		httpClient: safenet.NewClient(safenet.WithTimeout(5*time.Second), safenet.WithMaxRedirects(0)),
		urlBuilder: defaultCandidates,
	}
	for _, opt := range opts {
		opt(c)
	}
	return c
}

// Fetch probes secondary public ATS feeds for target.Slug and returns one RawPosting per live feed.
func (c *Client) Fetch(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult {
	start := time.Now()
	slug := strings.ToLower(strings.TrimSpace(target.Slug))
	res := contracts.FetchBatchResult{
		SchemaVersion: contracts.Version,
		CommandID:     target.CommandID,
		TargetType:    target.TargetType,
		SourceName:    "probe_ats",
		CompanyName:   target.CompanyName,
		Host:          slug,
		Status:        contracts.StatusOK,
	}
	if !secondarySlugRe.MatchString(slug) {
		res.Status = contracts.StatusError
		res.ErrorType = "invalid_slug"
		res.Error = fmt.Sprintf("invalid secondary ATS slug %q", slug)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	for _, cand := range c.urlBuilder(slug) {
		if ctx.Err() != nil {
			break
		}
		var resp *http.Response
		var err error
		if c.skipSafe {
			req, rerr := http.NewRequestWithContext(ctx, http.MethodGet, cand.url, nil)
			if rerr != nil {
				continue
			}
			resp, err = c.httpClient.Do(req)
		} else {
			resp, err = safenet.SafeGet(ctx, c.httpClient, cand.url, "", nil)
		}
		if err != nil {
			continue
		}
		if resp.StatusCode != http.StatusOK {
			resp.Body.Close()
			continue
		}
		body, rerr := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
		resp.Body.Close()
		if rerr != nil {
			continue
		}
		txt := strings.TrimSpace(string(body))
		count := 0
		switch cand.ats {
		case "freshteam", "breezy":
			if strings.HasPrefix(txt, "[") {
				var arr []json.RawMessage
				if json.Unmarshal([]byte(txt), &arr) == nil {
					count = len(arr)
				}
			}
		case "personio":
			count = strings.Count(txt, "<position>")
		case "teamtailor":
			count = strings.Count(txt, "<item>")
		case "bamboohr":
			if strings.HasPrefix(txt, "{") {
				var obj struct {
					Result []json.RawMessage `json:"result"`
				}
				if json.Unmarshal([]byte(txt), &obj) == nil {
					count = len(obj.Result)
				}
			}
		}
		if count > 0 {
			res.RawFetched += count
			res.Postings = append(res.Postings, contracts.RawPosting{
				SchemaVersion:    contracts.Version,
				CommandID:        target.CommandID,
				SourceName:       "probe_ats",
				ExternalID:       fmt.Sprintf("%d", count),
				CompanyName:      target.CompanyName,
				Title:            cand.ats,
				ApplyURL:         cand.url,
				SourceURL:        cand.url,
				ATSType:          cand.ats,
				PrimaryApplyKind: "direct_ats",
			})
		}
	}
	res.DurationMS = int(time.Since(start).Milliseconds())
	return res
}
