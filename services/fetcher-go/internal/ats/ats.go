// Package ats fetches public unauthenticated ATS JSON feeds (Greenhouse, Lever, Ashby).
// All network calls pass through limiter.Limiter and safenet.SafeGet.
package ats

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

const maxBodyBytes = 12 << 20 // 12 MB safety cap per ATS board response

var (
	slugRe     = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$`)
	blockTagRe = regexp.MustCompile(`(?i)<(br|p|div|li|h[1-6])[^>]*>`)
	htmlTagRe  = regexp.MustCompile(`<[^>]+>`)
	multiNLRe  = regexp.MustCompile(`\n{3,}`)

	// ErrUnsupportedATS is returned when target.SourceName has no registered adapter yet.
	ErrUnsupportedATS = errors.New("ats: unsupported source_name")
	// ErrInvalidSlug rejects path-traversal or malformed board slugs before building URLs.
	ErrInvalidSlug = errors.New("ats: invalid board slug")
)

// Fetcher is Go's implicit interface for any target fetcher adapter.
type Fetcher interface {
	Fetch(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult
}

// Endpoints lets tests redirect requests to local httptest.NewServer instances.
type Endpoints struct {
	GreenhouseBase string
	LeverBase      string
	AshbyBase      string
}

func defaultEndpoints() Endpoints {
	return Endpoints{
		GreenhouseBase: "https://boards-api.greenhouse.io",
		LeverBase:      "https://api.lever.co",
		AshbyBase:      "https://api.ashbyhq.com",
	}
}

// Client fetches public ATS boards using a shared HTTP client and concurrency limiter.
type Client struct {
	httpClient *http.Client
	lim        *limiter.Limiter
	endpoints  Endpoints
	skipSafe   bool // unexported; only enabled by unit tests hitting httptest.NewServer
}

// Option customizes an ats.Client.
type Option func(*Client)

func WithHTTPClient(c *http.Client) Option {
	return func(a *Client) {
		if c != nil {
			a.httpClient = c
		}
	}
}

func WithLimiter(l *limiter.Limiter) Option {
	return func(a *Client) {
		if l != nil {
			a.lim = l
		}
	}
}

func WithEndpoints(ep Endpoints) Option {
	return func(a *Client) {
		if ep.GreenhouseBase != "" {
			a.endpoints.GreenhouseBase = strings.TrimRight(ep.GreenhouseBase, "/")
		}
		if ep.LeverBase != "" {
			a.endpoints.LeverBase = strings.TrimRight(ep.LeverBase, "/")
		}
		if ep.AshbyBase != "" {
			a.endpoints.AshbyBase = strings.TrimRight(ep.AshbyBase, "/")
		}
	}
}

// New constructs a production ATS Client backed by safenet.NewClient and limiter.New.
func New(opts ...Option) *Client {
	c := &Client{
		httpClient: safenet.NewClient(safenet.WithTimeout(25 * time.Second)),
		lim:        limiter.New(),
		endpoints:  defaultEndpoints(),
	}
	for _, opt := range opts {
		opt(c)
	}
	return c
}

// StripHTML mirrors Python's ats_sync.strip_html().
func StripHTML(raw string) string {
	if raw == "" {
		return ""
	}
	unescaped := html.UnescapeString(raw)
	text := blockTagRe.ReplaceAllString(unescaped, "\n")
	text = htmlTagRe.ReplaceAllString(text, "")
	text = multiNLRe.ReplaceAllString(text, "\n\n")
	return strings.TrimSpace(text)
}

func inferWorkMode(location, jd string) string {
	hay := strings.ToLower(location + " " + jd)
	switch {
	case strings.Contains(hay, "hybrid"):
		return "hybrid"
	case strings.Contains(hay, "remote") || strings.Contains(hay, "work from home") || strings.Contains(hay, "wfh"):
		return "remote"
	case strings.Contains(hay, "onsite") || strings.Contains(hay, "on-site") || strings.Contains(hay, "in-office"):
		return "onsite"
	default:
		return "unknown"
	}
}

func parseISOTime(raw string) *time.Time {
	s := strings.TrimSpace(raw)
	if s == "" {
		return nil
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339} {
		if dt, err := time.Parse(layout, s); err == nil {
			utc := dt.UTC()
			return &utc
		}
	}
	return nil
}

// flexID accepts JSON numbers or strings (Greenhouse emits integer job IDs).
func flexID(raw json.RawMessage) string {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return ""
	}
	var s string
	if err := json.Unmarshal(trimmed, &s); err == nil {
		return s
	}
	return string(trimmed)
}

func (c *Client) targetURL(target contracts.FetchTarget) (apiURL, host string, err error) {
	slug := strings.TrimSpace(target.Slug)
	if !slugRe.MatchString(slug) {
		return "", "", fmt.Errorf("%w: %q", ErrInvalidSlug, slug)
	}
	escSlug := url.PathEscape(slug)
	switch strings.ToLower(strings.TrimSpace(target.SourceName)) {
	case "greenhouse":
		apiURL = fmt.Sprintf("%s/v1/boards/%s/jobs?content=true", c.endpoints.GreenhouseBase, escSlug)
	case "lever":
		apiURL = fmt.Sprintf("%s/v0/postings/%s?mode=json", c.endpoints.LeverBase, escSlug)
	case "ashby":
		apiURL = fmt.Sprintf("%s/posting-api/job-board/%s?includeCompensation=true", c.endpoints.AshbyBase, escSlug)
	default:
		return "", "", fmt.Errorf("%w: %q", ErrUnsupportedATS, target.SourceName)
	}
	host = limiter.HostName(apiURL)
	if target.Host != "" {
		host = strings.ToLower(strings.TrimSpace(target.Host))
	}
	return apiURL, host, nil
}

// Fetch executes one FetchTarget (Greenhouse, Lever, or Ashby) and returns a FetchBatchResult.
func (c *Client) Fetch(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult {
	start := time.Now()
	src := strings.ToLower(strings.TrimSpace(target.SourceName))
	res := contracts.FetchBatchResult{
		SchemaVersion: contracts.Version,
		CommandID:     target.CommandID,
		TargetType:    target.TargetType,
		SourceName:    src,
		CompanyName:   target.CompanyName,
		Host:          strings.ToLower(strings.TrimSpace(target.Host)),
		Status:        contracts.StatusOK,
		CooldownHours: 6,
	}

	apiURL, host, err := c.targetURL(target)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "invalid_target"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	res.Host = host

	// Honor Python's read-only DomainCooldown snapshot BEFORE acquiring a slot or making HTTP calls.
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

	var resp *http.Response
	if c.skipSafe {
		req, reqErr := http.NewRequestWithContext(ctx, http.MethodGet, apiURL, nil)
		if reqErr != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "request_error"
			res.Error = reqErr.Error()
			res.DurationMS = int(time.Since(start).Milliseconds())
			return res
		}
		req.Header.Set("User-Agent", "JobApplierLocal/1.0")
		resp, err = c.httpClient.Do(req)
	} else {
		resp, err = safenet.SafeGet(ctx, c.httpClient, apiURL, "", nil)
	}
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusTooManyRequests || resp.StatusCode == http.StatusForbidden {
		code := resp.StatusCode
		res.CooldownCode = &code
		if resp.StatusCode == http.StatusTooManyRequests {
			res.Status = contracts.StatusRateLimited
			res.ErrorType = "rate_limited_429"
		} else {
			res.Status = contracts.StatusError
			res.ErrorType = "blocked_403"
		}
		res.Error = fmt.Sprintf("%s returned HTTP %d", host, resp.StatusCode)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if resp.StatusCode == http.StatusNotFound || resp.StatusCode == http.StatusGone {
		res.Status = contracts.StatusError
		res.ErrorType = "slug_404"
		res.Error = fmt.Sprintf("%s returned HTTP %d", host, resp.StatusCode)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if resp.StatusCode != http.StatusOK {
		res.Status = contracts.StatusError
		res.ErrorType = "http_error"
		res.Error = fmt.Sprintf("%s returned HTTP %d", host, resp.StatusCode)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, maxBodyBytes))
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "read_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	var postings []contracts.RawPosting
	switch src {
	case "greenhouse":
		postings, err = parseGreenhouse(body, target)
	case "lever":
		postings, err = parseLever(body, target)
	case "ashby":
		postings, err = parseAshby(body, target)
	}
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "parse_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	res.Postings = postings
	res.RawFetched = len(postings)
	res.DurationMS = int(time.Since(start).Milliseconds())
	return res
}

// --- Provider JSON parsers (minimal structs capture only needed fields) ---

type greenhouseResp struct {
	Jobs []struct {
		ID             json.RawMessage `json:"id"`
		Title          string          `json:"title"`
		AbsoluteURL    string          `json:"absolute_url"`
		Content        string          `json:"content"`
		UpdatedAt      string          `json:"updated_at"`
		FirstPublished string          `json:"first_published"`
		Location       struct {
			Name string `json:"name"`
		} `json:"location"`
	} `json:"jobs"`
}

func parseGreenhouse(body []byte, target contracts.FetchTarget) ([]contracts.RawPosting, error) {
	var payload greenhouseResp
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, err
	}
	out := make([]contracts.RawPosting, 0, len(payload.Jobs))
	for _, j := range payload.Jobs {
		if j.AbsoluteURL == "" {
			continue
		}
		loc := strings.TrimSpace(j.Location.Name)
		jd := StripHTML(j.Content)
		ts := j.UpdatedAt
		if ts == "" {
			ts = j.FirstPublished
		}
		out = append(out, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "greenhouse",
			ExternalID:       flexID(j.ID),
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(j.Title),
			Location:         loc,
			WorkMode:         inferWorkMode(loc, jd),
			ApplyURL:         j.AbsoluteURL,
			SourceURL:        j.AbsoluteURL,
			JDRaw:            jd,
			ATSType:          "greenhouse",
			DatePosted:       parseISOTime(ts),
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}

type leverPosting struct {
	ID               string `json:"id"`
	Text             string `json:"text"`
	HostedURL        string `json:"hostedUrl"`
	ApplyURL         string `json:"applyUrl"`
	WorkplaceType    string `json:"workplaceType"`
	DescriptionPlain string `json:"descriptionPlain"`
	Description      string `json:"description"`
	AdditionalPlain  string `json:"additionalPlain"`
	Additional       string `json:"additional"`
	CreatedAt        *int64 `json:"createdAt"`
	Categories       struct {
		Location string `json:"location"`
	} `json:"categories"`
}

func parseLever(body []byte, target contracts.FetchTarget) ([]contracts.RawPosting, error) {
	var rows []leverPosting
	if err := json.Unmarshal(body, &rows); err != nil {
		return nil, err
	}
	out := make([]contracts.RawPosting, 0, len(rows))
	for _, j := range rows {
		if j.HostedURL == "" {
			continue
		}
		loc := strings.TrimSpace(j.Categories.Location)
		desc := j.DescriptionPlain
		if desc == "" {
			desc = j.Description
		}
		addl := j.AdditionalPlain
		if addl == "" {
			addl = j.Additional
		}
		parts := make([]string, 0, 2)
		if p := StripHTML(desc); p != "" {
			parts = append(parts, p)
		}
		if p := StripHTML(addl); p != "" {
			parts = append(parts, p)
		}
		jd := strings.Join(parts, "\n\n")

		wp := strings.ToLower(strings.TrimSpace(j.WorkplaceType))
		workMode := wp
		if workMode != "remote" && workMode != "hybrid" && workMode != "onsite" {
			workMode = inferWorkMode(loc, jd)
		}

		applyURL := j.ApplyURL
		if applyURL == "" {
			applyURL = j.HostedURL
		}
		var posted *time.Time
		if j.CreatedAt != nil {
			t := time.UnixMilli(*j.CreatedAt).UTC()
			posted = &t
		}
		out = append(out, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "lever",
			ExternalID:       j.ID,
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(j.Text),
			Location:         loc,
			WorkMode:         workMode,
			ApplyURL:         applyURL,
			SourceURL:        j.HostedURL,
			JDRaw:            jd,
			ATSType:          "lever",
			DatePosted:       posted,
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}

type ashbyResp struct {
	Jobs []struct {
		ID               string `json:"id"`
		Title            string `json:"title"`
		IsListed         *bool  `json:"isListed"`
		IsRemote         bool   `json:"isRemote"`
		Location         string `json:"location"`
		DescriptionPlain string `json:"descriptionPlain"`
		DescriptionHTML  string `json:"descriptionHtml"`
		JobURL           string `json:"jobUrl"`
		ApplyURL         string `json:"applyUrl"`
		PublishedAt      string `json:"publishedAt"`
		Compensation     struct {
			TierSummary string `json:"compensationTierSummary"`
		} `json:"compensation"`
	} `json:"jobs"`
}

func parseAshby(body []byte, target contracts.FetchTarget) ([]contracts.RawPosting, error) {
	var payload ashbyResp
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, err
	}
	out := make([]contracts.RawPosting, 0, len(payload.Jobs))
	for _, j := range payload.Jobs {
		if j.IsListed != nil && !*j.IsListed {
			continue
		}
		if j.JobURL == "" {
			continue
		}
		loc := strings.TrimSpace(j.Location)
		if j.IsRemote {
			if loc != "" {
				loc += " (Remote)"
			} else {
				loc = "Remote"
			}
		}
		desc := j.DescriptionPlain
		if desc == "" {
			desc = j.DescriptionHTML
		}
		jd := StripHTML(desc)
		applyURL := j.ApplyURL
		if applyURL == "" {
			applyURL = j.JobURL
		}
		workMode := inferWorkMode(loc, jd)
		if j.IsRemote {
			workMode = "remote"
		}
		out = append(out, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "ashby",
			ExternalID:       j.ID,
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(j.Title),
			Location:         loc,
			WorkMode:         workMode,
			ApplyURL:         applyURL,
			SourceURL:        j.JobURL,
			SalaryText:       strings.TrimSpace(j.Compensation.TierSummary),
			JDRaw:            jd,
			ATSType:          "ashby",
			DatePosted:       parseISOTime(j.PublishedAt),
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}
