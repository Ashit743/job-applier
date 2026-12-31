// Package ats fetches public unauthenticated ATS JSON feeds:
// Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, and Rippling.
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
	"strconv"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/location"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

const MaxBodyBytes = 32 << 20 // 32 MB safety cap per HTTP response (OpenAI Ashby JSON is ~15 MB)

var (
	slugRe     = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$`)
	blockTagRe = regexp.MustCompile(`(?i)<(br|p|div|li|h[1-6])[^>]*>`)
	htmlTagRe  = regexp.MustCompile(`<[^>]+>`)
	multiNLRe  = regexp.MustCompile(`\n{3,}`)

	// Work-mode regexes mirroring backend/app/services/ats.py infer_work_mode() (RE2 linear-time).
	wmLocRemoteRe = regexp.MustCompile(`\b(fully remote|remote-first|remote only|100% remote|work from home|wfh|remote)\b`)
	wmLocOnsiteRe = regexp.MustCompile(`\b(on-site|onsite|in-office|in office|wfo|work from office)\b`)
	wmJdHybridRe  = regexp.MustCompile(`\b(hybrid\s*(?:work|model|environment|role|schedule|working|policy|mode|approach|setup|arrangement)?|(?:1|2|3|4|two|three|four)\s*(?:[-–to ]+\s*(?:2|3|4|four))?\s*days?\s*(?:a\s+week|per\s+week|/week)?\s*(?:in[- ]?office|on[- ]?site|from\s+the?\s*office)|blend\s+of\s+(?:remote|in[- ]?office)|flexible\s+(?:hybrid|in[- ]?office)|in[- ]?person\s+(?:several|multiple|some|2|3)\s+days)\b`)
	wmJdRemoteRe  = regexp.MustCompile(`\b(fully remote|100% remote|remote[- ]first|work from home|work from anywhere|distributed[- ]first|permanently remote)\b`)
	wmJdOnsiteRe  = regexp.MustCompile(`\b(on[- ]?site\s+(?:role|position|requirement|at\s+our|in\s+our|only|environment|work|in\s+bengaluru|in\s+bangalore)|work\s+from\s+office|\bwfo\b|5\s*days?\s*(?:a\s+week|per\s+week)?\s*(?:in[- ]?office|on[- ]?site)|in[- ]?office\s+(?:role|expectation|requirement|presence|collaboration|full[- ]?time|position)|expected\s+to\s+(?:work|be)\s+(?:from|in)\s+(?:the\s+)?office|required\s+to\s+work\s+(?:on[- ]?site|from\s+(?:the\s+)?office))\b`)
	wmJdNoRemRe   = regexp.MustCompile(`(no remote|not remote|non-remote|remote\s+(?:work|option)\s+is\s+not|remote\s+debugging|remote\s+servers?|remote\s+procedure)`)
	wmJdRemPhrRe  = regexp.MustCompile(`\b(remote\s+(?:role|position|work|friendly|opportunity|option|days?|flexibility)|option\s+to\s+work\s+remotely|work\s+remotely)\b`)
	wmJdOfficeRe  = regexp.MustCompile(`\b(office|bengaluru|bangalore|in[- ]?person)\b`)
	wmJdInOffRe   = regexp.MustCompile(`\b(in[- ]?office|onsite|on[- ]?site)\b`)

	// ErrUnsupportedATS is returned when target.SourceName has no registered adapter.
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
	GreenhouseBase      string
	LeverBase           string
	AshbyBase           string
	SmartRecruitersBase string
	WorkableBase        string
	RecruiteeHostFmt    string // e.g. "https://%s.recruitee.com"
	RipplingBase        string
}

func defaultEndpoints() Endpoints {
	return Endpoints{
		GreenhouseBase:      "https://boards-api.greenhouse.io",
		LeverBase:           "https://api.lever.co",
		AshbyBase:           "https://api.ashbyhq.com",
		SmartRecruitersBase: "https://api.smartrecruiters.com",
		WorkableBase:        "https://apply.workable.com",
		RecruiteeHostFmt:    "https://%s.recruitee.com",
		RipplingBase:        "https://api.rippling.com",
	}
}

// Client fetches public ATS boards using a shared HTTP client and concurrency limiter.
type Client struct {
	httpClient *http.Client
	lim        *limiter.Limiter
	endpoints  Endpoints
	skipSafe   bool // unexported; only enabled by unit tests hitting httptest.NewServer
	sleepFn    func(context.Context, time.Duration) error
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

func WithSleep(fn func(context.Context, time.Duration) error) Option {
	return func(a *Client) {
		if fn != nil {
			a.sleepFn = fn
		}
	}
}

func defaultContextSleep(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return nil
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-timer.C:
		return nil
	case <-ctx.Done():
		return ctx.Err()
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
		if ep.SmartRecruitersBase != "" {
			a.endpoints.SmartRecruitersBase = strings.TrimRight(ep.SmartRecruitersBase, "/")
		}
		if ep.WorkableBase != "" {
			a.endpoints.WorkableBase = strings.TrimRight(ep.WorkableBase, "/")
		}
		if ep.RecruiteeHostFmt != "" {
			a.endpoints.RecruiteeHostFmt = ep.RecruiteeHostFmt
		}
		if ep.RipplingBase != "" {
			a.endpoints.RipplingBase = strings.TrimRight(ep.RipplingBase, "/")
		}
	}
}

// New constructs a production ATS Client backed by safenet.NewClient and limiter.New.
func New(opts ...Option) *Client {
	c := &Client{
		httpClient: safenet.NewClient(safenet.WithTimeout(25 * time.Second)),
		lim:        limiter.New(),
		endpoints:  defaultEndpoints(),
		sleepFn:    defaultContextSleep,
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

// InferWorkMode mirrors backend/app/services/ats.py infer_work_mode() exactly:
// explicit location signals first, then Indian + global JD body phrasing (first 12,000 chars).
func InferWorkMode(location, jd string) string {
	loc := strings.ToLower(location)
	jdLow := strings.ToLower(jd)
	if len(jdLow) > 12000 {
		jdLow = jdLow[:12000]
	}
	if wmLocRemoteRe.MatchString(loc) {
		if strings.Contains(loc, "hybrid") {
			return "hybrid"
		}
		return "remote"
	}
	if strings.Contains(loc, "hybrid") {
		return "hybrid"
	}
	if wmLocOnsiteRe.MatchString(loc) {
		return "onsite"
	}
	if wmJdHybridRe.MatchString(jdLow) {
		return "hybrid"
	}
	if wmJdRemoteRe.MatchString(jdLow) {
		return "remote"
	}
	if wmJdOnsiteRe.MatchString(jdLow) {
		return "onsite"
	}
	if strings.Contains(jdLow, "remote") && !wmJdNoRemRe.MatchString(jdLow) {
		if wmJdRemPhrRe.MatchString(jdLow) {
			if wmJdOfficeRe.MatchString(jdLow) {
				return "hybrid"
			}
			return "remote"
		}
	}
	if wmJdInOffRe.MatchString(jdLow) {
		return "onsite"
	}
	return "unknown"
}

// ParseFlexibleTime parses RFC3339, ISO date, and common English portal date formats into UTC.
func ParseFlexibleTime(raw string) *time.Time {
	s := strings.TrimSpace(raw)
	if s == "" {
		return nil
	}
	sNorm := strings.Replace(s, "+0000", "+00:00", 1)
	layouts := []string{
		time.RFC3339Nano,
		time.RFC3339,
		"2006-01-02T15:04:05",
		"2006-01-02",
		"January 2, 2006",
		"Jan 2, 2006",
	}
	for _, layout := range layouts {
		if dt, err := time.Parse(layout, sNorm); err == nil {
			utc := dt.UTC()
			return &utc
		}
	}
	return nil
}

// CooldownHoursFromHeader converts Retry-After seconds into clamped [1, 24] cooldown hours.
func CooldownHoursFromHeader(retryAfter string) int {
	secs, err := strconv.Atoi(strings.TrimSpace(retryAfter))
	if err != nil || secs <= 0 {
		return 6
	}
	hours := (secs + 3599) / 3600
	if hours < 1 {
		return 1
	}
	if hours > 24 {
		return 24
	}
	return hours
}

// flexID accepts JSON numbers or strings (Greenhouse/Recruitee emit integer job IDs).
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

func isTransientStatus(code int) bool {
	return code == http.StatusBadGateway || code == http.StatusServiceUnavailable || code == http.StatusGatewayTimeout
}

func (c *Client) doGet(ctx context.Context, rawURL string) (*http.Response, error) {
	if c.skipSafe {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("User-Agent", "JobApplierLocal/1.0")
		return c.httpClient.Do(req)
	}
	return safenet.SafeGet(ctx, c.httpClient, rawURL, "", nil)
}

// doGetWithRetry performs 1 bounded context-aware retry for transient 502/503/504 responses.
// 429 and all other non-transient statuses are returned immediately without retrying.
func (c *Client) doGetWithRetry(ctx context.Context, rawURL string) (*http.Response, error) {
	const maxRetries = 1
	for attempt := 0; ; attempt++ {
		resp, err := c.doGet(ctx, rawURL)
		if err != nil {
			return nil, err
		}
		if !isTransientStatus(resp.StatusCode) || attempt >= maxRetries {
			return resp, nil
		}
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		resp.Body.Close()
		if err := c.sleepFn(ctx, 250*time.Millisecond); err != nil {
			return nil, err
		}
	}
}

func applyHTTPError(res *contracts.FetchBatchResult, host string, resp *http.Response) {
	code := resp.StatusCode
	switch code {
	case http.StatusTooManyRequests:
		res.Status = contracts.StatusRateLimited
		res.ErrorType = "rate_limited_429"
		res.CooldownCode = &code
		res.CooldownHours = CooldownHoursFromHeader(resp.Header.Get("Retry-After"))
	case http.StatusForbidden:
		res.Status = contracts.StatusError
		res.ErrorType = "blocked_403"
		res.CooldownCode = &code
		res.CooldownHours = CooldownHoursFromHeader(resp.Header.Get("Retry-After"))
	case http.StatusNotFound, http.StatusGone:
		res.Status = contracts.StatusError
		res.ErrorType = "slug_404"
	default:
		res.Status = contracts.StatusError
		res.ErrorType = "http_error"
	}
	res.Error = fmt.Sprintf("%s returned HTTP %d", host, code)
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
	case "smartrecruiters":
		apiURL = fmt.Sprintf("%s/v1/companies/%s/postings?offset=0&limit=100", c.endpoints.SmartRecruitersBase, escSlug)
	case "workable":
		apiURL = fmt.Sprintf("%s/api/v1/widget/accounts/%s", c.endpoints.WorkableBase, escSlug)
	case "recruitee":
		base := c.endpoints.RecruiteeHostFmt
		if strings.Contains(base, "%s") {
			base = fmt.Sprintf(base, escSlug)
		}
		apiURL = strings.TrimRight(base, "/") + "/api/offers/"
	case "rippling_ats":
		apiURL = fmt.Sprintf("%s/platform/api/ats/v1/board/%s/jobs", c.endpoints.RipplingBase, escSlug)
	default:
		return "", "", fmt.Errorf("%w: %q", ErrUnsupportedATS, target.SourceName)
	}
	host = limiter.HostName(apiURL)
	return apiURL, host, nil
}

// Fetch executes one public ATS FetchTarget and returns a FetchBatchResult.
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

	switch src {
	case "smartrecruiters":
		c.fetchSmartRecruiters(ctx, target, host, &res)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	case "rippling_ats":
		c.fetchRippling(ctx, target, host, &res)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	resp, err := c.doGetWithRetry(ctx, apiURL)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	if resp.StatusCode != http.StatusOK {
		defer resp.Body.Close()
		applyHTTPError(&res, host, resp)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, MaxBodyBytes))
	resp.Body.Close()
	// Large Ashby JSON responses (e.g. OpenAI ~15 MB) can hit io.ErrUnexpectedEOF; retry once.
	if err != nil && src == "ashby" && errors.Is(err, io.ErrUnexpectedEOF) {
		if serr := c.sleepFn(ctx, 250*time.Millisecond); serr != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = serr.Error()
			res.DurationMS = int(time.Since(start).Milliseconds())
			return res
		}
		resp2, rerr := c.doGet(ctx, apiURL)
		if rerr != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = rerr.Error()
			res.DurationMS = int(time.Since(start).Milliseconds())
			return res
		}
		if resp2.StatusCode != http.StatusOK {
			defer resp2.Body.Close()
			applyHTTPError(&res, host, resp2)
			res.DurationMS = int(time.Since(start).Milliseconds())
			return res
		}
		body, err = io.ReadAll(io.LimitReader(resp2.Body, MaxBodyBytes))
		resp2.Body.Close()
	}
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
	case "workable":
		postings, err = parseWorkable(body, target)
	case "recruitee":
		postings, err = parseRecruitee(body, target)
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

// --- Single-request parsers ---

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
			WorkMode:         InferWorkMode(loc, jd),
			ApplyURL:         j.AbsoluteURL,
			SourceURL:        j.AbsoluteURL,
			JDRaw:            jd,
			ATSType:          "greenhouse",
			DatePosted:       ParseFlexibleTime(ts),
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
			workMode = InferWorkMode(loc, jd)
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
		workMode := InferWorkMode(loc, jd)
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
			DatePosted:       ParseFlexibleTime(j.PublishedAt),
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}

type workableResp struct {
	Jobs []struct {
		Shortcode      string `json:"shortcode"`
		Title          string `json:"title"`
		City           string `json:"city"`
		State          string `json:"state"`
		Country        string `json:"country"`
		Telecommuting  bool   `json:"telecommuting"`
		URL            string `json:"url"`
		ApplicationURL string `json:"application_url"`
		Description    string `json:"description"`
		PublishedOn    string `json:"published_on"`
	} `json:"jobs"`
}

func parseWorkable(body []byte, target contracts.FetchTarget) ([]contracts.RawPosting, error) {
	var payload workableResp
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, err
	}
	out := make([]contracts.RawPosting, 0, len(payload.Jobs))
	for _, j := range payload.Jobs {
		if j.URL == "" {
			continue
		}
		parts := make([]string, 0, 3)
		for _, p := range []string{j.City, j.State, j.Country} {
			if s := strings.TrimSpace(p); s != "" {
				parts = append(parts, s)
			}
		}
		loc := strings.Join(parts, ", ")
		if j.Telecommuting {
			if loc != "" {
				loc += " (Remote)"
			} else {
				loc = "Remote"
			}
		}
		applyURL := j.ApplicationURL
		if applyURL == "" {
			applyURL = j.URL
		}
		workMode := InferWorkMode(loc, "")
		if j.Telecommuting {
			workMode = "remote"
		}
		out = append(out, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "workable",
			ExternalID:       strings.TrimSpace(j.Shortcode),
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(j.Title),
			Location:         loc,
			WorkMode:         workMode,
			ApplyURL:         applyURL,
			SourceURL:        j.URL,
			JDRaw:            StripHTML(j.Description),
			ATSType:          "workable",
			DatePosted:       ParseFlexibleTime(j.PublishedOn),
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}

type recruiteeResp struct {
	Offers []struct {
		ID              json.RawMessage `json:"id"`
		Title           string          `json:"title"`
		Location        string          `json:"location"`
		City            string          `json:"city"`
		Country         string          `json:"country"`
		CareersURL      string          `json:"careers_url"`
		CareersApplyURL string          `json:"careers_apply_url"`
		Description     string          `json:"description"`
		Requirements    string          `json:"requirements"`
		Remote          bool            `json:"remote"`
		Hybrid          bool            `json:"hybrid"`
		PublishedAt     string          `json:"published_at"`
		CreatedAt       string          `json:"created_at"`
		Salary          struct {
			Currency string          `json:"currency"`
			Min      json.RawMessage `json:"min"`
			Max      json.RawMessage `json:"max"`
		} `json:"salary"`
	} `json:"offers"`
}

func parseRecruitee(body []byte, target contracts.FetchTarget) ([]contracts.RawPosting, error) {
	var payload recruiteeResp
	if err := json.Unmarshal(body, &payload); err != nil {
		return nil, err
	}
	out := make([]contracts.RawPosting, 0, len(payload.Offers))
	for _, j := range payload.Offers {
		if j.CareersURL == "" {
			continue
		}
		loc := strings.TrimSpace(j.Location)
		if loc == "" {
			parts := make([]string, 0, 2)
			for _, p := range []string{j.City, j.Country} {
				if s := strings.TrimSpace(p); s != "" {
					parts = append(parts, s)
				}
			}
			loc = strings.Join(parts, ", ")
		}
		jdParts := make([]string, 0, 2)
		if p := StripHTML(j.Description); p != "" {
			jdParts = append(jdParts, p)
		}
		if p := StripHTML(j.Requirements); p != "" {
			jdParts = append(jdParts, p)
		}
		jd := strings.Join(jdParts, "\n\n")
		salary := ""
		mn, mx := flexID(j.Salary.Min), flexID(j.Salary.Max)
		if mn != "" || mx != "" {
			salary = strings.TrimSpace(fmt.Sprintf("%s %s-%s", j.Salary.Currency, mn, mx))
		}
		workMode := InferWorkMode(loc, jd)
		if j.Remote {
			workMode = "remote"
		} else if j.Hybrid {
			workMode = "hybrid"
		}
		applyURL := j.CareersApplyURL
		if applyURL == "" {
			applyURL = j.CareersURL
		}
		ts := j.PublishedAt
		if ts == "" {
			ts = j.CreatedAt
		}
		out = append(out, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "recruitee",
			ExternalID:       flexID(j.ID),
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(j.Title),
			Location:         loc,
			WorkMode:         workMode,
			ApplyURL:         applyURL,
			SourceURL:        j.CareersURL,
			SalaryText:       salary,
			JDRaw:            jd,
			ATSType:          "recruitee",
			DatePosted:       ParseFlexibleTime(ts),
			PrimaryApplyKind: "direct_ats",
		})
	}
	return out, nil
}

// --- Paginated / detail-fetching ATS providers ---

type srListResp struct {
	TotalFound int `json:"totalFound"`
	Content    []struct {
		ID           string `json:"id"`
		Name         string `json:"name"`
		ReleasedDate string `json:"releasedDate"`
		Location     struct {
			FullLocation string `json:"fullLocation"`
			City         string `json:"city"`
			Region       string `json:"region"`
			Country      string `json:"country"`
			Remote       bool   `json:"remote"`
			Hybrid       bool   `json:"hybrid"`
		} `json:"location"`
	} `json:"content"`
}

type srDetailResp struct {
	PostingURL string `json:"postingUrl"`
	ApplyURL   string `json:"applyUrl"`
	JobAd      struct {
		Sections map[string]struct {
			Text string `json:"text"`
		} `json:"sections"`
	} `json:"jobAd"`
}

var srMegaBoards = map[string]bool{
	"boschgroup": true,
	"eurofins":   true,
	"sap":        true,
}

func (c *Client) fetchSmartRecruiters(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	escSlug := url.PathEscape(strings.TrimSpace(target.Slug))
	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 25 {
		maxPages = 25
	}
	const limit = 100
	const maxDetails = 25
	const detailDelay = 150 * time.Millisecond
	offset := 0
	totalFound := 0
	useCountryIN := srMegaBoards[strings.ToLower(strings.TrimSpace(target.Slug))]

	type srCandidate struct {
		id           string
		title        string
		loc          string
		releasedDate string
		remote       bool
		hybrid       bool
		jobURL       string
		applyURL     string
		jd           string
		isBLR        bool
		isReview     bool
	}
	var candidates []srCandidate

	for page := 0; page < maxPages; page++ {
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		countryParam := ""
		if useCountryIN {
			countryParam = "&country=in"
		}
		pageURL := fmt.Sprintf("%s/v1/companies/%s/postings?offset=%d&limit=%d%s", c.endpoints.SmartRecruitersBase, escSlug, offset, limit, countryParam)
		resp, err := c.doGetWithRetry(ctx, pageURL)
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = err.Error()
			return
		}
		if resp.StatusCode != http.StatusOK {
			applyHTTPError(res, host, resp)
			resp.Body.Close()
			return
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, MaxBodyBytes))
		resp.Body.Close()
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "read_error"
			res.Error = err.Error()
			return
		}
		var payload srListResp
		if err := json.Unmarshal(body, &payload); err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "parse_error"
			res.Error = err.Error()
			return
		}
		// Dynamically switch mega-boards (>500 global roles) to server-side country=in filtering.
		if page == 0 && !useCountryIN && payload.TotalFound > 500 {
			useCountryIN = true
			offset = 0
			totalFound = 0
			candidates = nil
			res.RawFetched = 0
			page = -1
			continue
		}
		if payload.TotalFound > 0 {
			totalFound = payload.TotalFound
		}
		if len(payload.Content) == 0 {
			break
		}
		for _, raw := range payload.Content {
			loc := strings.TrimSpace(raw.Location.FullLocation)
			if loc == "" {
				parts := make([]string, 0, 3)
				for _, p := range []string{raw.Location.City, raw.Location.Region, raw.Location.Country} {
					if s := strings.TrimSpace(p); s != "" {
						parts = append(parts, s)
					}
				}
				loc = strings.Join(parts, ", ")
			}
			jobURL := fmt.Sprintf("https://jobs.smartrecruiters.com/%s/%s", target.Slug, raw.ID)
			isBLR := location.LooksBengaluru(loc)
			candidates = append(candidates, srCandidate{
				id:           raw.ID,
				title:        strings.TrimSpace(raw.Name),
				loc:          loc,
				releasedDate: raw.ReleasedDate,
				remote:       raw.Location.Remote,
				hybrid:       raw.Location.Hybrid,
				jobURL:       jobURL,
				applyURL:     jobURL,
				isBLR:        isBLR,
				isReview:     !isBLR && location.PendingReview(loc),
			})
		}
		offset += len(payload.Content)
		res.RawFetched = offset
		if (totalFound > 0 && offset >= totalFound) || (totalFound == 0 && len(payload.Content) < limit) {
			break
		}
	}

	// Prioritize direct Bengaluru matches ahead of PendingReview rows in the detail budget.
	detailOrder := make([]int, 0, len(candidates))
	for i := range candidates {
		if candidates[i].id != "" && candidates[i].isBLR {
			detailOrder = append(detailOrder, i)
		}
	}
	for i := range candidates {
		if candidates[i].id != "" && candidates[i].isReview {
			detailOrder = append(detailOrder, i)
		}
	}
	detailsFetched := 0
	for _, idx := range detailOrder {
		if detailsFetched >= maxDetails {
			break
		}
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if detailsFetched > 0 {
			if err := c.sleepFn(ctx, detailDelay); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		cand := &candidates[idx]
		detURL := fmt.Sprintf("%s/v1/companies/%s/postings/%s", c.endpoints.SmartRecruitersBase, escSlug, url.PathEscape(cand.id))
		if dr, derr := c.doGetWithRetry(ctx, detURL); derr == nil {
			if dr.StatusCode == http.StatusTooManyRequests {
				applyHTTPError(res, host, dr)
				dr.Body.Close()
				return
			}
			if dr.StatusCode == http.StatusOK {
				if db, rerr := io.ReadAll(io.LimitReader(dr.Body, MaxBodyBytes)); rerr == nil {
					var det srDetailResp
					if json.Unmarshal(db, &det) == nil {
						if det.PostingURL != "" {
							cand.jobURL = det.PostingURL
						}
						if det.ApplyURL != "" {
							cand.applyURL = det.ApplyURL
						}
						var secParts []string
						for _, k := range []string{"companyDescription", "jobDescription", "qualifications", "additionalInformation"} {
							if s := StripHTML(det.JobAd.Sections[k].Text); s != "" {
								secParts = append(secParts, s)
							}
						}
						cand.jd = strings.Join(secParts, "\n\n")
					}
				}
			}
			dr.Body.Close()
			detailsFetched++
		}
	}

	for _, cand := range candidates {
		workMode := InferWorkMode(cand.loc, cand.jd)
		if cand.remote {
			workMode = "remote"
		} else if cand.hybrid {
			workMode = "hybrid"
		}
		res.Postings = append(res.Postings, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "smartrecruiters",
			ExternalID:       cand.id,
			CompanyName:      target.CompanyName,
			Title:            cand.title,
			Location:         cand.loc,
			WorkMode:         workMode,
			ApplyURL:         cand.applyURL,
			SourceURL:        cand.jobURL,
			JDRaw:            cand.jd,
			ATSType:          "smartrecruiters",
			DatePosted:       ParseFlexibleTime(cand.releasedDate),
			PrimaryApplyKind: "direct_ats",
		})
	}
}

type ripplingJob struct {
	UUID         string          `json:"uuid"`
	Name         string          `json:"name"`
	URL          string          `json:"url"`
	WorkLocation json.RawMessage `json:"workLocation"`
}

func ripplingLocation(raw json.RawMessage) string {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return ""
	}
	var obj struct {
		Label string `json:"label"`
	}
	if json.Unmarshal(trimmed, &obj) == nil && obj.Label != "" {
		return obj.Label
	}
	var s string
	if json.Unmarshal(trimmed, &s) == nil {
		return s
	}
	return ""
}

func (c *Client) fetchRippling(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	escSlug := url.PathEscape(strings.TrimSpace(target.Slug))
	listURL := fmt.Sprintf("%s/platform/api/ats/v1/board/%s/jobs", c.endpoints.RipplingBase, escSlug)
	resp, err := c.doGetWithRetry(ctx, listURL)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		return
	}
	if resp.StatusCode != http.StatusOK {
		applyHTTPError(res, host, resp)
		resp.Body.Close()
		return
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, MaxBodyBytes))
	resp.Body.Close()
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "read_error"
		res.Error = err.Error()
		return
	}
	var rows []ripplingJob
	if err := json.Unmarshal(body, &rows); err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "parse_error"
		res.Error = err.Error()
		return
	}
	res.RawFetched = len(rows)
	const maxDetails = 25
	const detailDelay = 150 * time.Millisecond

	type ripplingCandidate struct {
		uuid     string
		title    string
		loc      string
		applyURL string
		jd       string
		posted   *time.Time
		isBLR    bool
	}
	candidates := make([]ripplingCandidate, 0, len(rows))
	for _, j := range rows {
		loc := strings.TrimSpace(ripplingLocation(j.WorkLocation))
		isBLR := location.LooksBengaluru(loc)
		if loc != "" && !isBLR && !location.PendingReview(loc) {
			continue
		}
		applyURL := strings.TrimSpace(j.URL)
		if applyURL == "" {
			applyURL = fmt.Sprintf("https://ats.rippling.com/%s/jobs/%s", target.Slug, j.UUID)
		}
		candidates = append(candidates, ripplingCandidate{
			uuid:     j.UUID,
			title:    strings.TrimSpace(j.Name),
			loc:      loc,
			applyURL: applyURL,
			jd:       fmt.Sprintf("Official %s careers listing.", target.CompanyName),
			isBLR:    isBLR,
		})
	}

	// Prioritize direct Bengaluru matches ahead of PendingReview / blank-location rows.
	detailOrder := make([]int, 0, len(candidates))
	for i := range candidates {
		if candidates[i].uuid != "" && candidates[i].isBLR {
			detailOrder = append(detailOrder, i)
		}
	}
	for i := range candidates {
		if candidates[i].uuid != "" && !candidates[i].isBLR {
			detailOrder = append(detailOrder, i)
		}
	}
	detailsFetched := 0
	for _, idx := range detailOrder {
		if detailsFetched >= maxDetails {
			break
		}
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if detailsFetched > 0 {
			if err := c.sleepFn(ctx, detailDelay); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		cand := &candidates[idx]
		detURL := fmt.Sprintf("%s/platform/api/ats/v1/board/%s/jobs/%s", c.endpoints.RipplingBase, escSlug, url.PathEscape(cand.uuid))
		if dr, derr := c.doGetWithRetry(ctx, detURL); derr == nil {
			if dr.StatusCode == http.StatusTooManyRequests {
				applyHTTPError(res, host, dr)
				dr.Body.Close()
				return
			}
			if dr.StatusCode == http.StatusOK {
				if db, rerr := io.ReadAll(io.LimitReader(dr.Body, MaxBodyBytes)); rerr == nil {
					var dd struct {
						CreatedOn   string          `json:"createdOn"`
						Description json.RawMessage `json:"description"`
					}
					if json.Unmarshal(db, &dd) == nil {
						cand.posted = ParseFlexibleTime(dd.CreatedOn)
						var descObj struct {
							Role    string `json:"role"`
							Company string `json:"company"`
						}
						if json.Unmarshal(dd.Description, &descObj) == nil && (descObj.Role != "" || descObj.Company != "") {
							var parts []string
							if p := StripHTML(descObj.Role); p != "" {
								parts = append(parts, p)
							}
							if p := StripHTML(descObj.Company); p != "" {
								parts = append(parts, p)
							}
							if len(parts) > 0 {
								cand.jd = strings.Join(parts, "\n\n")
							}
						} else {
							var descStr string
							if json.Unmarshal(dd.Description, &descStr) == nil && descStr != "" {
								cand.jd = StripHTML(descStr)
							}
						}
					}
				}
			}
			dr.Body.Close()
			detailsFetched++
		}
	}

	for _, cand := range candidates {
		res.Postings = append(res.Postings, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "rippling_ats",
			ExternalID:       cand.uuid,
			CompanyName:      target.CompanyName,
			Title:            cand.title,
			Location:         cand.loc,
			WorkMode:         InferWorkMode(cand.loc, cand.jd),
			ApplyURL:         cand.applyURL,
			SourceURL:        cand.applyURL,
			JDRaw:            cand.jd,
			ATSType:          "custom",
			DatePosted:       cand.posted,
			PrimaryApplyKind: "direct_ats",
		})
	}
}
