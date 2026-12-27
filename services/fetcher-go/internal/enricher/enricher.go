// Package enricher performs single-URL JD upgrades and liveness checks
// (Amazon, Phenom, Eightfold, and JSON-LD HTML fallback) while honoring NEVER_FETCH_HOSTS & limiter.
package enricher

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/ats"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/jsonld"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

var (
	amazonIDRe    = regexp.MustCompile(`/jobs/(\d+)`)
	eightfoldIDRe = regexp.MustCompile(`/job/(\d+)`)
	closedPhrases = []string{
		"no longer accepting applications",
		"position has been filled",
		"job is no longer available",
		"this job has expired",
		"this position is closed",
		"role has been closed",
		"posting has closed",
	}
)

type Client struct {
	httpClient *http.Client
	lim        *limiter.Limiter
	skipSafe   bool
}

func New(opts ...func(*Client)) *Client {
	c := &Client{
		httpClient: safenet.NewClient(safenet.WithTimeout(12 * time.Second)),
		lim:        limiter.New(),
	}
	for _, opt := range opts {
		opt(c)
	}
	return c
}

func WithHTTPClient(hc *http.Client) func(*Client) {
	return func(c *Client) {
		if hc != nil {
			c.httpClient = hc
		}
	}
}

func WithLimiter(l *limiter.Limiter) func(*Client) {
	return func(c *Client) {
		if l != nil {
			c.lim = l
		}
	}
}

// Fetch handles enrich_jd and liveness_check targets.
func (c *Client) Fetch(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult {
	start := time.Now()
	host := limiter.HostName(target.URL)
	if target.Host != "" {
		host = strings.ToLower(strings.TrimSpace(target.Host))
	}
	res := contracts.FetchBatchResult{
		SchemaVersion: contracts.Version,
		CommandID:     target.CommandID,
		TargetType:    target.TargetType,
		SourceName:    target.SourceName,
		CompanyName:   target.CompanyName,
		Host:          host,
		Status:        contracts.StatusOK,
		CooldownHours: 6,
	}

	if target.URL == "" || (!c.skipSafe && safenet.IsBlockedHost(target.URL)) {
		res.Status = contracts.StatusError
		res.ErrorType = "blocked_host"
		res.Error = "refusing to fetch blocked or empty URL"
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if msg := target.ActiveCooldowns[host]; msg != "" {
		res.Status = contracts.StatusCooldown
		res.Error = msg
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	release, err := c.lim.Acquire(ctx, host)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "cancelled"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	defer release()

	jd := ""
	closed := false
	statusCode := 0
	retryAfter := ""

	switch {
	case strings.Contains(strings.ToLower(target.URL), "amazon.jobs"):
		jd, statusCode, retryAfter, err = c.enrichAmazon(ctx, target)
	case limiter.IsEightfoldHost(target.URL):
		jd, statusCode, retryAfter, err = c.enrichEightfold(ctx, target)
	default:
		jd, closed, statusCode, retryAfter, err = c.enrichJSONLD(ctx, target.URL)
	}

	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if statusCode == http.StatusTooManyRequests || statusCode == http.StatusForbidden {
		code := statusCode
		res.CooldownCode = &code
		res.CooldownHours = ats.CooldownHoursFromHeader(retryAfter)
		res.Status = contracts.StatusError
		res.ErrorType = "blocked_403"
		if code == http.StatusTooManyRequests {
			res.Status = contracts.StatusRateLimited
			res.ErrorType = "rate_limited_429"
		}
		res.Error = fmt.Sprintf("%s returned HTTP %d", host, code)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if closed {
		res.ErrorType = "closed_404"
		res.Error = "posting closed or removed"
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if jd != "" {
		res.RawFetched = 1
		res.Postings = []contracts.RawPosting{{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       target.SourceName,
			CompanyName:      target.CompanyName,
			ApplyURL:         target.URL,
			SourceURL:        target.URL,
			JDRaw:            jd,
			PrimaryApplyKind: "direct_ats",
		}}
	}
	res.DurationMS = int(time.Since(start).Milliseconds())
	return res
}

func (c *Client) get(ctx context.Context, rawURL string) (*http.Response, error) {
	if c.skipSafe {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err != nil {
			return nil, err
		}
		return c.httpClient.Do(req)
	}
	return safenet.SafeGet(ctx, c.httpClient, rawURL, "", nil)
}

func (c *Client) enrichAmazon(ctx context.Context, target contracts.FetchTarget) (string, int, string, error) {
	m := amazonIDRe.FindStringSubmatch(target.URL)
	if len(m) < 2 {
		return "", 0, "", nil
	}
	jid := m[1]
	u := "https://www.amazon.jobs/en/search.json?base_query=" + url.QueryEscape(jid) + "&result_limit=5"
	resp, err := c.get(ctx, u)
	if err != nil {
		return "", 0, "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", resp.StatusCode, resp.Header.Get("Retry-After"), nil
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
	if err != nil {
		return "", 0, "", err
	}
	var payload struct {
		Jobs []struct {
			ID          string `json:"id"`
			IDIcims     string `json:"id_icims"`
			JobPath     string `json:"job_path"`
			Description string `json:"description"`
			BasicQual   string `json:"basic_qualifications"`
			PrefQual    string `json:"preferred_qualifications"`
		} `json:"jobs"`
	}
	if json.Unmarshal(body, &payload) != nil {
		return "", http.StatusOK, "", nil
	}
	for _, j := range payload.Jobs {
		if j.IDIcims == jid || j.ID == jid || strings.Contains(j.JobPath, "/"+jid+"/") {
			var parts []string
			for _, p := range []string{j.Description, j.BasicQual, j.PrefQual} {
				if s := ats.StripHTML(p); s != "" {
					parts = append(parts, s)
				}
			}
			return strings.Join(parts, "\n\n"), http.StatusOK, "", nil
		}
	}
	return "", http.StatusOK, "", nil
}

func (c *Client) enrichEightfold(ctx context.Context, target contracts.FetchTarget) (string, int, string, error) {
	base, domain, ok := limiter.EightfoldPortalTarget(target.URL, target.CompanyName)
	if !ok {
		return "", 0, "", nil
	}
	m := eightfoldIDRe.FindStringSubmatch(target.URL)
	if len(m) < 2 {
		return "", 0, "", nil
	}
	q := url.Values{"position_id": {m[1]}, "domain": {domain}}
	resp, err := c.get(ctx, base+"/api/pcsx/position_details?"+q.Encode())
	if err != nil {
		return "", 0, "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", resp.StatusCode, resp.Header.Get("Retry-After"), nil
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
	if err != nil {
		return "", 0, "", err
	}
	var payload struct {
		Data struct {
			JobDescription string `json:"jobDescription"`
			Description    string `json:"description"`
		} `json:"data"`
	}
	if json.Unmarshal(body, &payload) != nil {
		return "", http.StatusOK, "", nil
	}
	desc := payload.Data.JobDescription
	if desc == "" {
		desc = payload.Data.Description
	}
	return ats.StripHTML(desc), http.StatusOK, "", nil
}

func (c *Client) enrichJSONLD(ctx context.Context, rawURL string) (jd string, closed bool, status int, retryAfter string, err error) {
	resp, err := c.get(ctx, rawURL)
	if err != nil {
		return "", false, 0, "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusNotFound || resp.StatusCode == http.StatusGone {
		return "", true, resp.StatusCode, "", nil
	}
	if resp.StatusCode != http.StatusOK {
		return "", false, resp.StatusCode, resp.Header.Get("Retry-After"), nil
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
	if err != nil {
		return "", false, http.StatusOK, "", err
	}
	htmlStr := string(body)
	low := strings.ToLower(htmlStr)
	for _, ph := range closedPhrases {
		if strings.Contains(low, ph) {
			return "", true, http.StatusOK, "", nil
		}
	}
	for _, p := range jsonld.ParseJobPostingJSONLD(htmlStr, rawURL, "") {
		if p.JDRaw != "" {
			return p.JDRaw, false, http.StatusOK, "", nil
		}
	}
	return "", false, http.StatusOK, "", nil
}
