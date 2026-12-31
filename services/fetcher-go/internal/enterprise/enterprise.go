// Package enterprise fetches official Tier-1 enterprise career APIs:
// Amazon, Atlassian, Eightfold PCSX, Phenom, and Oracle Recruiting Cloud.
// All requests flow through limiter.Limiter (strict Eightfold 2.5-4.5s jitter) and safenet.
package enterprise

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"math"
	"math/rand/v2"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/ats"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/location"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

// PhenomBases maps lowercase company names to all 23 official Phenom widget bases (for enricher reuse).
var PhenomBases = map[string]string{
	"cisco":                "https://careers.cisco.com",
	"adobe":                "https://careers.adobe.com",
	"ge healthcare":        "https://careers.gehealthcare.com",
	"mastercard":           "https://careers.mastercard.com",
	"hpe":                  "https://careers.hpe.com",
	"philips":              "https://www.careers.philips.com",
	"evernorth":            "https://jobs.thecignagroup.com",
	"merck kgaa":           "https://careers.merckgroup.com",
	"danaher":              "https://jobs.danaher.com",
	"gsk":                  "https://jobs.gsk.com",
	"thermo fisher":        "https://jobs.thermofisher.com",
	"eli lilly":            "https://careers.lilly.com",
	"roche":                "https://careers.roche.com",
	"athenahealth":         "https://careers.athenahealth.com",
	"state street":         "https://careers.statestreet.com",
	"baker hughes":         "https://careers.bakerhughes.com",
	"ge aerospace":         "https://careers.geaerospace.com",
	"abb":                  "https://careers.abb",
	"ebay":                 "https://jobs.ebayinc.com",
	"wex":                  "https://careers.wexinc.com",
	"idfc first bank":      "https://careers.idfcfirst.bank.in",
	"ecolab":               "https://jobs.ecolab.com",
	"siemens healthineers": "https://careers.siemens-healthineers.com",
}

func buildKnownSets(raw []string) (urls, ids map[string]struct{}) {
	urls = make(map[string]struct{})
	ids = make(map[string]struct{})
	for _, item := range raw {
		s := strings.TrimSpace(item)
		if s == "" {
			continue
		}
		if strings.HasPrefix(s, "id:") {
			if id := strings.TrimSpace(strings.TrimPrefix(s, "id:")); id != "" {
				ids[id] = struct{}{}
			}
			continue
		}
		urls[s] = struct{}{}
		base := strings.SplitN(s, "?", 2)[0]
		urls[base] = struct{}{}
	}
	return urls, ids
}

func sanitizeRedirectLocation(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return "(empty)"
	}
	if u, err := url.Parse(s); err == nil && (u.Scheme != "" || u.Host != "") {
		out := u.Scheme + "://" + u.Host + u.Path
		if len(out) > 240 {
			return out[:240]
		}
		return out
	}
	if len(s) > 240 {
		return s[:240]
	}
	return s
}

func parseEightfoldDomainAndQuery(rawDomain string) (domain, query string) {
	domain = strings.TrimSpace(rawDomain)
	query = "software engineer"
	if idx := strings.Index(domain, "|query="); idx >= 0 {
		query = domain[idx+len("|query="):]
		domain = strings.TrimSpace(domain[:idx])
	}
	return domain, query
}

// Client fetches official enterprise career APIs.
type Client struct {
	httpClient   *http.Client
	lim          *limiter.Limiter
	amazonBase   string
	atlassianURL string
	skipSafe     bool // unit-test-only flag for local httptest.NewServer
	baseOverride string
	sleepFn      func(context.Context, time.Duration) error
	jitterFn     func(min, max time.Duration) time.Duration
}

type Option func(*Client)

func WithHTTPClient(hc *http.Client) Option {
	return func(c *Client) {
		if hc != nil {
			c.httpClient = hc
		}
	}
}

func WithLimiter(l *limiter.Limiter) Option {
	return func(c *Client) {
		if l != nil {
			c.lim = l
		}
	}
}

func WithSleep(fn func(context.Context, time.Duration) error) Option {
	return func(c *Client) {
		if fn != nil {
			c.sleepFn = fn
		}
	}
}

func WithJitterFunc(fn func(min, max time.Duration) time.Duration) Option {
	return func(c *Client) {
		if fn != nil {
			c.jitterFn = fn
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

func defaultJitter(min, max time.Duration) time.Duration {
	if max <= min {
		return min
	}
	return min + time.Duration(rand.Int64N(int64(max-min)+1))
}

func eightfoldJitterBounds(target contracts.FetchTarget) (minD, maxD time.Duration) {
	minMS := target.EightfoldJitterMinMS
	if minMS < 2500 {
		minMS = 2500
	}
	maxMS := target.EightfoldJitterMaxMS
	if maxMS < minMS {
		maxMS = 4500
		if maxMS < minMS {
			maxMS = minMS
		}
	}
	return time.Duration(minMS) * time.Millisecond, time.Duration(maxMS) * time.Millisecond
}

func parseEpochValue(s string) *time.Time {
	if n, err := strconv.ParseInt(s, 10, 64); err == nil {
		if n <= 0 {
			return nil
		}
		if n >= 1_000_000_000_000 {
			t := time.UnixMilli(n).UTC()
			return &t
		}
		t := time.Unix(n, 0).UTC()
		return &t
	}
	if f, err := strconv.ParseFloat(s, 64); err == nil {
		if math.IsNaN(f) || math.IsInf(f, 0) || f <= 0 {
			return nil
		}
		if f >= 1e12 {
			t := time.UnixMilli(int64(f)).UTC()
			return &t
		}
		sec, frac := math.Modf(f)
		t := time.Unix(int64(sec), int64(frac*1e9)).UTC()
		return &t
	}
	return nil
}

func parseFlexibleTimestamp(raw json.RawMessage) *time.Time {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return nil
	}
	var str string
	if err := json.Unmarshal(trimmed, &str); err == nil {
		str = strings.TrimSpace(str)
		if str == "" {
			return nil
		}
		if t := ats.ParseFlexibleTime(str); t != nil {
			return t
		}
		return parseEpochValue(str)
	}
	return parseEpochValue(string(trimmed))
}

func New(opts ...Option) *Client {
	c := &Client{
		httpClient:   safenet.NewClient(safenet.WithTimeout(22 * time.Second)),
		lim:          limiter.New(),
		amazonBase:   "https://www.amazon.jobs",
		atlassianURL: "https://www.atlassian.com/endpoint/careers/listings",
		sleepFn:      defaultContextSleep,
		jitterFn:     defaultJitter,
	}
	for _, opt := range opts {
		opt(c)
	}
	return c
}

func (c *Client) doReq(ctx context.Context, method, rawURL string, jsonBody any) (*http.Response, error) {
	if !c.skipSafe {
		if _, err := safenet.ValidateURL(rawURL, ""); err != nil {
			return nil, err
		}
	}
	var bodyReader io.Reader
	if jsonBody != nil {
		b, err := json.Marshal(jsonBody)
		if err != nil {
			return nil, err
		}
		bodyReader = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, rawURL, bodyReader)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36")
	req.Header.Set("Accept", "application/json")
	if jsonBody != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	return c.httpClient.Do(req)
}

func setHTTPError(res *contracts.FetchBatchResult, host string, resp *http.Response) {
	code := resp.StatusCode
	switch code {
	case http.StatusTooManyRequests:
		res.Status = contracts.StatusRateLimited
		res.ErrorType = "rate_limited_429"
		res.CooldownCode = &code
		res.CooldownHours = ats.CooldownHoursFromHeader(resp.Header.Get("Retry-After"))
	case http.StatusForbidden:
		res.Status = contracts.StatusError
		res.ErrorType = "blocked_403"
		res.CooldownCode = &code
		res.CooldownHours = ats.CooldownHoursFromHeader(resp.Header.Get("Retry-After"))
	default:
		res.Status = contracts.StatusError
		res.ErrorType = "http_error"
	}
	res.Error = fmt.Sprintf("%s returned HTTP %d", host, code)
}

func rawIDString(raw json.RawMessage) string {
	s := strings.TrimSpace(string(raw))
	if s == "" || s == "null" {
		return ""
	}
	return strings.Trim(s, `"`)
}

func looksBengaluru(s string) bool {
	return location.LooksBengaluru(s)
}

// Fetch executes one enterprise portal FetchTarget.
func (c *Client) Fetch(ctx context.Context, target contracts.FetchTarget) contracts.FetchBatchResult {
	start := time.Now()
	src := strings.ToLower(strings.TrimSpace(target.SourceName))
	host := strings.ToLower(strings.TrimSpace(target.Host))
	if host == "" {
		host = limiter.HostName(target.URL)
	}
	res := contracts.FetchBatchResult{
		SchemaVersion: contracts.Version,
		CommandID:     target.CommandID,
		TargetType:    target.TargetType,
		SourceName:    src,
		CompanyName:   target.CompanyName,
		Host:          host,
		Status:        contracts.StatusOK,
		CooldownHours: 6,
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

	switch src {
	case "amazon_jobs":
		c.fetchAmazon(ctx, target, host, &res)
	case "atlassian_careers":
		c.fetchAtlassian(ctx, target, host, &res)
	case "eightfold_pcsx":
		c.fetchEightfold(ctx, target, host, &res)
	case "phenom_official":
		c.fetchPhenom(ctx, target, host, &res)
	case "oracle_cloud":
		c.fetchOracleCloud(ctx, target, host, &res)
	default:
		res.Status = contracts.StatusError
		res.ErrorType = "unsupported_portal"
		res.Error = fmt.Sprintf("enterprise: unsupported source_name %q", src)
	}
	res.DurationMS = int(time.Since(start).Milliseconds())
	return res
}

func (c *Client) fetchAmazon(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 25 {
		maxPages = 25
	}
	base := c.amazonBase
	if c.baseOverride != "" {
		base = c.baseOverride
	}
	seen := make(map[string]struct{})
	totalHits := 0

	for page := 0; page < maxPages; page++ {
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if page > 0 {
			if err := c.sleepFn(ctx, 200*time.Millisecond); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		offset := page * 100
		u := fmt.Sprintf("%s/en/search.json?normalized_country_code%%5B%%5D=IND&normalized_city_name%%5B%%5D=Bengaluru&category%%5B%%5D=software-development&result_limit=100&offset=%d&sort=recent", strings.TrimRight(base, "/"), offset)
		resp, err := c.doReq(ctx, http.MethodGet, u, nil)
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = err.Error()
			return
		}
		if resp.StatusCode != http.StatusOK {
			setHTTPError(res, host, resp)
			resp.Body.Close()
			return
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
		resp.Body.Close()
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "read_error"
			res.Error = err.Error()
			return
		}
		var payload struct {
			Hits int `json:"hits"`
			Jobs []struct {
				ID          string `json:"id"`
				IDIcims     string `json:"id_icims"`
				Title       string `json:"title"`
				JobPath     string `json:"job_path"`
				NormLoc     string `json:"normalized_location"`
				City        string `json:"city"`
				CountryCode string `json:"country_code"`
				Description string `json:"description"`
				BasicQual   string `json:"basic_qualifications"`
				PrefQual    string `json:"preferred_qualifications"`
				PostedDate  string `json:"posted_date"`
			} `json:"jobs"`
		}
		if err := json.Unmarshal(body, &payload); err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "parse_error"
			res.Error = err.Error()
			return
		}
		if len(payload.Jobs) == 0 {
			break
		}
		if payload.Hits > 0 {
			totalHits = payload.Hits
		}
		res.RawFetched += len(payload.Jobs)
		for _, j := range payload.Jobs {
			extID := j.IDIcims
			if extID == "" {
				extID = j.ID
			}
			if extID != "" {
				if _, dup := seen[extID]; dup {
					continue
				}
				seen[extID] = struct{}{}
			}
			if j.JobPath == "" {
				continue
			}
			applyURL := j.JobPath
			if strings.HasPrefix(applyURL, "/") {
				applyURL = "https://www.amazon.jobs" + applyURL
			}
			loc := j.NormLoc
			if loc == "" {
				loc = strings.TrimSpace(j.City + ", " + j.CountryCode)
			}
			var parts []string
			for _, p := range []string{j.Description, j.BasicQual, j.PrefQual} {
				if s := ats.StripHTML(p); s != "" {
					parts = append(parts, s)
				}
			}
			jd := strings.Join(parts, "\n\n")
			res.Postings = append(res.Postings, contracts.RawPosting{
				SchemaVersion:    contracts.Version,
				CommandID:        target.CommandID,
				SourceName:       "amazon_jobs",
				ExternalID:       extID,
				CompanyName:      "Amazon",
				Title:            strings.TrimSpace(j.Title),
				Location:         loc,
				WorkMode:         ats.InferWorkMode(loc, jd),
				ApplyURL:         applyURL,
				SourceURL:        applyURL,
				JDRaw:            jd,
				ATSType:          "custom",
				DatePosted:       ats.ParseFlexibleTime(j.PostedDate),
				PrimaryApplyKind: "direct_ats",
			})
		}
		if (totalHits > 0 && offset+len(payload.Jobs) >= totalHits) || (totalHits == 0 && len(payload.Jobs) < 100) {
			break
		}
	}
}

func (c *Client) fetchAtlassian(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	if strings.EqualFold(strings.TrimSpace(target.Domain), "disabled") {
		res.Status = contracts.StatusNotModified
		res.Error = "disabled: 14 runs / 0 fetched"
		return
	}
	u := c.atlassianURL
	if c.baseOverride != "" {
		u = strings.TrimRight(c.baseOverride, "/") + "/endpoint/careers/listings"
	}
	resp, err := c.doReq(ctx, http.MethodGet, u, nil)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		setHTTPError(res, host, resp)
		return
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "read_error"
		res.Error = err.Error()
		return
	}
	var rows []struct {
		ID               json.RawMessage `json:"id"`
		Title            string          `json:"title"`
		ApplyURL         string          `json:"applyUrl"`
		Locations        []string        `json:"locations"`
		Overview         string          `json:"overview"`
		Responsibilities string          `json:"responsibilities"`
		Qualifications   string          `json:"qualifications"`
	}
	if err := json.Unmarshal(body, &rows); err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "parse_error"
		res.Error = err.Error()
		return
	}
	res.RawFetched = len(rows)
	for _, j := range rows {
		matchedLoc := ""
		for _, l := range j.Locations {
			if looksBengaluru(l) {
				matchedLoc = l
				break
			}
		}
		if matchedLoc == "" || j.ApplyURL == "" {
			continue
		}
		var parts []string
		for _, p := range []string{j.Overview, j.Responsibilities, j.Qualifications} {
			if s := ats.StripHTML(p); s != "" {
				parts = append(parts, s)
			}
		}
		jd := strings.Join(parts, "\n\n")
		atsType := "custom"
		if strings.Contains(strings.ToLower(j.ApplyURL), "icims.com") {
			atsType = "icims"
		}
		res.Postings = append(res.Postings, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "atlassian_careers",
			ExternalID:       strings.Trim(string(j.ID), `"`),
			CompanyName:      "Atlassian",
			Title:            strings.TrimSpace(j.Title),
			Location:         matchedLoc,
			WorkMode:         ats.InferWorkMode(strings.Join(j.Locations, " "), jd),
			ApplyURL:         strings.TrimSpace(j.ApplyURL),
			SourceURL:        strings.TrimSpace(j.ApplyURL),
			JDRaw:            jd,
			ATSType:          atsType,
			PrimaryApplyKind: "direct_ats",
		})
	}
}

func (c *Client) fetchEightfold(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	baseURL := strings.TrimRight(target.URL, "/")
	domain, query := parseEightfoldDomainAndQuery(target.Domain)
	if baseURL == "" || domain == "" {
		if b, d, ok := limiter.EightfoldPortalTarget("https://"+host+"/careers/job/0", target.CompanyName); ok {
			if baseURL == "" {
				baseURL = b
			}
			if domain == "" {
				domain = d
			}
		}
	}
	if c.baseOverride != "" {
		baseURL = strings.TrimRight(c.baseOverride, "/")
	}
	if baseURL == "" || domain == "" {
		res.Status = contracts.StatusError
		res.ErrorType = "invalid_target"
		res.Error = "eightfold_pcsx requires base url and domain"
		return
	}

	const pageSize = 10 // Eightfold server caps page size at 10
	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 20 {
		maxPages = 10
	}
	type efPos struct {
		ID                 json.RawMessage `json:"id"`
		ATSJobID           json.RawMessage `json:"atsJobId"`
		DisplayJobID       json.RawMessage `json:"displayJobId"`
		Name               string          `json:"name"`
		Department         string          `json:"department"`
		PositionURL        string          `json:"positionUrl"`
		WorkLocationOption string          `json:"workLocationOption"`
		StdLocations       []string        `json:"standardizedLocations"`
		Locations          []string        `json:"locations"`
		PostedTs           json.RawMessage `json:"postedTs"`
		CreationTs         json.RawMessage `json:"creationTs"`
	}
	var positions []efPos
	seen := make(map[string]struct{})
	minJitter, maxJitter := eightfoldJitterBounds(target)
	knownURLs, knownIDs := buildKnownSets(target.KnownURLs)

	for page := 0; page < maxPages; page++ {
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if page > 0 {
			gap := c.jitterFn(minJitter, maxJitter)
			if gap < minJitter {
				gap = minJitter
			}
			if err := c.sleepFn(ctx, gap); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		startOff := page * pageSize
		q := url.Values{
			"domain":   {domain},
			"query":    {query},
			"location": {"Bengaluru, Karnataka, India"},
			"start":    {fmt.Sprintf("%d", startOff)},
			"num":      {fmt.Sprintf("%d", pageSize)},
		}
		resp, err := c.doReq(ctx, http.MethodGet, baseURL+"/api/pcsx/search?"+q.Encode(), nil)
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = err.Error()
			return
		}
		if resp.StatusCode != http.StatusOK {
			// Immediately abort remaining pages on 429/403 so Python trips DomainCooldown.
			setHTTPError(res, host, resp)
			resp.Body.Close()
			return
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
		resp.Body.Close()
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "read_error"
			res.Error = err.Error()
			return
		}
		var payload struct {
			Data struct {
				Count     int     `json:"count"`
				Positions []efPos `json:"positions"`
			} `json:"data"`
		}
		if err := json.Unmarshal(body, &payload); err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "parse_error"
			res.Error = err.Error()
			return
		}
		if len(payload.Data.Positions) == 0 {
			break
		}
		for _, p := range payload.Data.Positions {
			pid := strings.Trim(string(p.ID), `"`)
			if pid != "" {
				if _, dup := seen[pid]; dup {
					continue
				}
				seen[pid] = struct{}{}
			}
			positions = append(positions, p)
		}
		if (payload.Data.Count > 0 && startOff+len(payload.Data.Positions) >= payload.Data.Count) || len(payload.Data.Positions) < pageSize {
			break
		}
	}

	res.RawFetched = len(positions)
	detailsFetched := 0
	maxDetails := 14
	if strings.EqualFold(host, "apply.careers.microsoft.com") || strings.EqualFold(strings.TrimSpace(target.CompanyName), "Microsoft") {
		maxDetails = 6
	}
	for _, p := range positions {
		pid := strings.Trim(string(p.ID), `"`)
		locs := p.StdLocations
		if len(locs) == 0 {
			locs = p.Locations
		}
		matchedLoc := "Bengaluru, India"
		if len(locs) > 0 {
			matchedLoc = ""
			for _, l := range locs {
				if looksBengaluru(l) {
					matchedLoc = l
					break
				}
			}
			if matchedLoc == "" {
				continue
			}
		}
		posURL := strings.TrimSpace(p.PositionURL)
		if strings.HasPrefix(posURL, "/") {
			posURL = baseURL + posURL
		}
		if posURL == "" && pid != "" {
			posURL = fmt.Sprintf("%s/careers/job/%s", baseURL, pid)
		}
		extID := rawIDString(p.ATSJobID)
		if extID == "" {
			extID = rawIDString(p.DisplayJobID)
		}
		if extID == "" {
			extID = pid
		}
		posBase := strings.SplitN(posURL, "?", 2)[0]
		_, knownByPID := knownIDs[pid]
		_, knownByExt := knownIDs[extID]
		_, knownByURL := knownURLs[posURL]
		_, knownByBase := knownURLs[posBase]
		skipDetail := (pid != "" && knownByPID) || (extID != "" && knownByExt) || (posURL != "" && (knownByURL || knownByBase))
		jd := fmt.Sprintf("Official %s Careers listing (%s).", target.CompanyName, p.Department)
		if pid != "" && !skipDetail && detailsFetched < maxDetails {
			if detailsFetched > 0 {
				detGap := c.jitterFn(1500*time.Millisecond, 3000*time.Millisecond)
				if detGap < 1500*time.Millisecond {
					detGap = 1500 * time.Millisecond
				}
				if err := c.sleepFn(ctx, detGap); err != nil {
					res.Status = contracts.StatusError
					res.ErrorType = "cancelled"
					res.Error = err.Error()
					return
				}
			}
			dq := url.Values{"position_id": {pid}, "domain": {domain}}
			dr, derr := c.doReq(ctx, http.MethodGet, baseURL+"/api/pcsx/position_details?"+dq.Encode(), nil)
			if derr == nil {
				if dr.StatusCode == http.StatusTooManyRequests || dr.StatusCode == http.StatusForbidden {
					setHTTPError(res, host, dr)
					dr.Body.Close()
					return
				}
				if dr.StatusCode == http.StatusOK {
					if db, rerr := io.ReadAll(io.LimitReader(dr.Body, ats.MaxBodyBytes)); rerr == nil {
						var det struct {
							Data struct {
								JobDescription string `json:"jobDescription"`
								Description    string `json:"description"`
							} `json:"data"`
						}
						if json.Unmarshal(db, &det) == nil {
							rawDesc := det.Data.JobDescription
							if rawDesc == "" {
								rawDesc = det.Data.Description
							}
							if stripped := ats.StripHTML(rawDesc); len(stripped) > 80 {
								jd = stripped
							}
						}
					}
				}
				dr.Body.Close()
				detailsFetched++
			}
		}
		posted := parseFlexibleTimestamp(p.PostedTs)
		if posted == nil {
			posted = parseFlexibleTimestamp(p.CreationTs)
		}
		workMode := ats.InferWorkMode(matchedLoc+" "+p.WorkLocationOption, jd)
		if wlo := strings.ToLower(strings.TrimSpace(p.WorkLocationOption)); wlo == "remote" || wlo == "hybrid" || wlo == "onsite" {
			workMode = wlo
		}
		res.Postings = append(res.Postings, contracts.RawPosting{
			SchemaVersion:    contracts.Version,
			CommandID:        target.CommandID,
			SourceName:       "eightfold_pcsx",
			ExternalID:       extID,
			CompanyName:      target.CompanyName,
			Title:            strings.TrimSpace(p.Name),
			Location:         matchedLoc,
			WorkMode:         workMode,
			ApplyURL:         posURL,
			SourceURL:        posURL,
			JDRaw:            jd,
			ATSType:          "custom",
			DatePosted:       posted,
			PrimaryApplyKind: "direct_ats",
		})
	}
}

func (c *Client) fetchPhenom(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	baseURL := strings.TrimRight(target.URL, "/")
	if baseURL == "" {
		baseURL = "https://" + host
	}
	if c.baseOverride != "" {
		baseURL = strings.TrimRight(c.baseOverride, "/")
	}
	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 10 {
		maxPages = 10
	}
	const pageSize = 60
	detailsFetched := 0
	const maxDetails = 30
	seen := make(map[string]struct{})
	knownURLs, knownIDs := buildKnownSets(target.KnownURLs)
	from := 0

	selectedFields := map[string]any{"city": []string{"Bangalore", "Bengaluru"}}
	if strings.EqualFold(strings.TrimSpace(target.Domain), "country:india") {
		selectedFields = map[string]any{"country": []string{"India"}}
	}
	for page := 0; page < maxPages; page++ {
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if page > 0 {
			if err := c.sleepFn(ctx, 200*time.Millisecond); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		payload := map[string]any{
			"lang":            "en_us",
			"deviceType":      "desktop",
			"country":         "us",
			"pageName":        "search-results",
			"ddoKey":          "refineSearch",
			"from":            from,
			"jobs":            true,
			"size":            pageSize,
			"keywords":        "software engineer",
			"global":          true,
			"selected_fields": selectedFields,
		}
		resp, err := c.doReq(ctx, http.MethodPost, baseURL+"/widgets", payload)
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = err.Error()
			return
		}
		if resp.StatusCode != http.StatusOK {
			setHTTPError(res, host, resp)
			resp.Body.Close()
			return
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
		resp.Body.Close()
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "read_error"
			res.Error = err.Error()
			return
		}
		var out struct {
			RefineSearch struct {
				TotalHits int `json:"totalHits"`
				Data      struct {
					Jobs []struct {
						JobSeqNo          string   `json:"jobSeqNo"`
						JobID             string   `json:"jobId"`
						ReqID             string   `json:"reqId"`
						Title             string   `json:"title"`
						City              string   `json:"city"`
						State             string   `json:"state"`
						Location          string   `json:"location"`
						CityStateCountry  string   `json:"cityStateCountry"`
						DescriptionTeaser string   `json:"descriptionTeaser"`
						ApplyURL          string   `json:"applyUrl"`
						MLSkills          []string `json:"ml_skills"`
						PostedDate        string   `json:"postedDate"`
						DateCreated       string   `json:"dateCreated"`
					} `json:"jobs"`
				} `json:"data"`
			} `json:"refineSearch"`
		}
		if err := json.Unmarshal(body, &out); err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "parse_error"
			res.Error = err.Error()
			return
		}
		jobs := out.RefineSearch.Data.Jobs
		if len(jobs) == 0 {
			break
		}
		res.RawFetched += len(jobs)
		for _, j := range jobs {
			seq := j.JobSeqNo
			if seq == "" {
				seq = j.JobID
			}
			if seq != "" {
				if _, dup := seen[seq]; dup {
					continue
				}
				seen[seq] = struct{}{}
			}
			locRaw := strings.TrimSpace(strings.Join([]string{j.City, j.State, j.Location, j.CityStateCountry}, " "))
			if !looksBengaluru(locRaw) {
				continue
			}
			applyURL := strings.TrimSpace(j.ApplyURL)
			if applyURL == "" && seq != "" {
				applyURL = fmt.Sprintf("%s/global/en/job/%s", baseURL, seq)
			}
			if applyURL == "" {
				continue
			}
			applyBase := strings.SplitN(applyURL, "?", 2)[0]
			_, knownSeq := knownIDs[seq]
			_, knownReq := knownIDs[j.ReqID]
			_, knownJobID := knownIDs[j.JobID]
			_, knownURL := knownURLs[applyURL]
			_, knownBase := knownURLs[applyBase]
			skipDetail := (seq != "" && knownSeq) || (j.ReqID != "" && knownReq) || (j.JobID != "" && knownJobID) || knownURL || knownBase
			jd := ats.StripHTML(j.DescriptionTeaser)
			if seq != "" && !skipDetail && detailsFetched < maxDetails {
				if detailsFetched > 0 {
					if err := c.sleepFn(ctx, 200*time.Millisecond); err != nil {
						res.Status = contracts.StatusError
						res.ErrorType = "cancelled"
						res.Error = err.Error()
						return
					}
				}
				detPayload := map[string]any{
					"lang": "en_us", "deviceType": "desktop", "country": "us",
					"pageName": "job", "ddoKey": "jobDetail", "jobSeqNo": seq,
				}
				if dr, derr := c.doReq(ctx, http.MethodPost, baseURL+"/widgets", detPayload); derr == nil {
					if dr.StatusCode == http.StatusOK {
						if db, rerr := io.ReadAll(io.LimitReader(dr.Body, ats.MaxBodyBytes)); rerr == nil {
							var d struct {
								JobDetail struct {
									Data struct {
										Job struct {
											Description string `json:"description"`
										} `json:"job"`
									} `json:"data"`
								} `json:"jobDetail"`
							}
							if json.Unmarshal(db, &d) == nil {
								if full := ats.StripHTML(d.JobDetail.Data.Job.Description); len(full) > len(jd) {
									jd = full
								}
							}
						}
					}
					dr.Body.Close()
					detailsFetched++
				}
			}
			if len(j.MLSkills) > 0 {
				limit := len(j.MLSkills)
				if limit > 25 {
					limit = 25
				}
				jd = strings.TrimSpace(jd + "\n\nSkills: " + strings.Join(j.MLSkills[:limit], ", "))
			}
			atsType := "custom"
			if strings.Contains(strings.ToLower(applyURL), "myworkdayjobs.com") {
				atsType = "workday"
			}
			extID := j.ReqID
			if extID == "" {
				extID = j.JobID
			}
			ts := j.PostedDate
			if ts == "" {
				ts = j.DateCreated
			}
			res.Postings = append(res.Postings, contracts.RawPosting{
				SchemaVersion:    contracts.Version,
				CommandID:        target.CommandID,
				SourceName:       "phenom_official",
				ExternalID:       extID,
				CompanyName:      target.CompanyName,
				Title:            strings.TrimSpace(j.Title),
				Location:         locRaw,
				WorkMode:         ats.InferWorkMode(locRaw, jd),
				ApplyURL:         applyURL,
				SourceURL:        applyURL,
				JDRaw:            jd,
				ATSType:          atsType,
				DatePosted:       ats.ParseFlexibleTime(ts),
				PrimaryApplyKind: "direct_ats",
			})
		}
		from += len(jobs)
		if (out.RefineSearch.TotalHits > 0 && from >= out.RefineSearch.TotalHits) || (out.RefineSearch.TotalHits == 0 && len(jobs) < pageSize) {
			break
		}
	}
}

func (c *Client) fetchOracleCloud(ctx context.Context, target contracts.FetchTarget, host string, res *contracts.FetchBatchResult) {
	siteNumber := target.Slug
	if siteNumber == "" {
		res.Status = contracts.StatusError
		res.ErrorType = "invalid_target"
		res.Error = "oracle_cloud requires site_number in slug"
		return
	}
	baseURL := "https://" + host
	if c.baseOverride != "" {
		baseURL = strings.TrimRight(c.baseOverride, "/")
	}
	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 10 {
		maxPages = 10
	}
	// Never follow cross-host SSO/login redirects or bypass WAF on Oracle Cloud.
	oracleClient := *c.httpClient
	oracleClient.CheckRedirect = func(_ *http.Request, _ []*http.Request) error {
		return http.ErrUseLastResponse
	}
	doOracleGet := func(rawURL string) (*http.Response, error) {
		if !c.skipSafe {
			if _, err := safenet.ValidateURL(rawURL, ""); err != nil {
				return nil, err
			}
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36")
		req.Header.Set("Accept", "application/json")
		return oracleClient.Do(req)
	}
	seen := make(map[string]struct{})
	knownURLs, knownIDs := buildKnownSets(target.KnownURLs)
	detailsFetched := 0
	const maxDetails = 16

	for page := 0; page < maxPages; page++ {
		if ctx.Err() != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "cancelled"
			res.Error = ctx.Err().Error()
			return
		}
		if page > 0 {
			if err := c.sleepFn(ctx, 200*time.Millisecond); err != nil {
				res.Status = contracts.StatusError
				res.ErrorType = "cancelled"
				res.Error = err.Error()
				return
			}
		}
		offset := page * 50
		u := fmt.Sprintf("%s/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=%s,limit=50,offset=%d,keyword=Software,location=India", baseURL, url.PathEscape(siteNumber), offset)
		resp, err := doOracleGet(u)
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "network_error"
			res.Error = err.Error()
			return
		}
		if resp.StatusCode >= 300 && resp.StatusCode < 400 {
			safeLoc := sanitizeRedirectLocation(resp.Header.Get("Location"))
			log.Printf("oracle_cloud %s returned HTTP %d Location=%s", host, resp.StatusCode, safeLoc)
			res.Status = contracts.StatusError
			res.ErrorType = "redirect_302"
			res.Error = fmt.Sprintf("%s returned HTTP %d (redirect_302 -> %s)", host, resp.StatusCode, safeLoc)
			resp.Body.Close()
			return
		}
		if resp.StatusCode != http.StatusOK {
			setHTTPError(res, host, resp)
			resp.Body.Close()
			return
		}
		body, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
		resp.Body.Close()
		if err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "read_error"
			res.Error = err.Error()
			return
		}
		var payload struct {
			Items []struct {
				TotalJobsCount  int `json:"TotalJobsCount"`
				RequisitionList []struct {
					ID                  json.RawMessage `json:"Id"`
					Title               string          `json:"Title"`
					PrimaryLocation     string          `json:"PrimaryLocation"`
					ShortDescriptionStr string          `json:"ShortDescriptionStr"`
					PostedDate          string          `json:"PostedDate"`
					SecondaryLocations  []struct {
						Name string `json:"Name"`
					} `json:"secondaryLocations"`
				} `json:"requisitionList"`
			} `json:"items"`
		}
		if err := json.Unmarshal(body, &payload); err != nil {
			res.Status = contracts.StatusError
			res.ErrorType = "parse_error"
			res.Error = err.Error()
			return
		}
		if len(payload.Items) == 0 || len(payload.Items[0].RequisitionList) == 0 {
			break
		}
		item := payload.Items[0]
		res.RawFetched += len(item.RequisitionList)
		for _, req := range item.RequisitionList {
			rid := strings.Trim(string(req.ID), `"`)
			if rid == "" {
				continue
			}
			if _, dup := seen[rid]; dup {
				continue
			}
			seen[rid] = struct{}{}
			sec := make([]string, 0, len(req.SecondaryLocations))
			for _, s := range req.SecondaryLocations {
				sec = append(sec, s.Name)
			}
			applyURL := fmt.Sprintf("https://%s/hcmUI/CandidateExperience/en/sites/%s/job/%s", host, siteNumber, rid)
			_, knownByID := knownIDs[rid]
			_, knownByURL := knownURLs[applyURL]
			skipDetail := knownByID || knownByURL
			locBlob := strings.TrimSpace(req.PrimaryLocation + " " + strings.Join(sec, " "))
			jd := ats.StripHTML(req.ShortDescriptionStr)
			fetchedDetail := false
			if !skipDetail && detailsFetched < maxDetails && (looksBengaluru(locBlob) || strings.EqualFold(strings.TrimSpace(locBlob), "india")) {
				if detailsFetched > 0 {
					if err := c.sleepFn(ctx, 200*time.Millisecond); err != nil {
						res.Status = contracts.StatusError
						res.ErrorType = "cancelled"
						res.Error = err.Error()
						return
					}
				}
				du := fmt.Sprintf("%s/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails?onlyData=true&finder=ById;Id=%%22%s%%22,siteNumber=%s", baseURL, url.QueryEscape(rid), url.QueryEscape(siteNumber))
				if dr, derr := doOracleGet(du); derr == nil {
					if dr.StatusCode >= 300 && dr.StatusCode < 400 {
						safeLoc := sanitizeRedirectLocation(dr.Header.Get("Location"))
						log.Printf("oracle_cloud %s detail returned HTTP %d Location=%s", host, dr.StatusCode, safeLoc)
						dr.Body.Close()
						continue
					}
					if dr.StatusCode == http.StatusOK {
						if db, rerr := io.ReadAll(io.LimitReader(dr.Body, ats.MaxBodyBytes)); rerr == nil {
							var det struct {
								Items []struct {
									Desc string `json:"ExternalDescriptionStr"`
									Qual string `json:"ExternalQualificationsStr"`
									Resp string `json:"ExternalResponsibilitiesStr"`
								} `json:"items"`
							}
							if json.Unmarshal(db, &det) == nil && len(det.Items) > 0 {
								var parts []string
								for _, p := range []string{det.Items[0].Desc, det.Items[0].Qual, det.Items[0].Resp} {
									if s := ats.StripHTML(p); s != "" {
										parts = append(parts, s)
									}
								}
								if len(parts) > 0 {
									jd = strings.Join(parts, "\n\n")
								}
							}
						}
					}
					dr.Body.Close()
					detailsFetched++
					fetchedDetail = true
				}
			}
			_ = fetchedDetail
			if !location.AcceptedOrReview(locBlob, jd) {
				continue
			}
			res.Postings = append(res.Postings, contracts.RawPosting{
				SchemaVersion:    contracts.Version,
				CommandID:        target.CommandID,
				SourceName:       "oracle_cloud",
				ExternalID:       rid,
				CompanyName:      target.CompanyName,
				Title:            strings.TrimSpace(req.Title),
				Location:         req.PrimaryLocation,
				WorkMode:         ats.InferWorkMode(req.PrimaryLocation, jd),
				ApplyURL:         applyURL,
				SourceURL:        applyURL,
				JDRaw:            jd,
				ATSType:          "custom",
				DatePosted:       ats.ParseFlexibleTime(req.PostedDate),
				PrimaryApplyKind: "direct_ats",
			})
		}
		if (item.TotalJobsCount > 0 && offset+len(item.RequisitionList) >= item.TotalJobsCount) || len(item.RequisitionList) < 50 {
			break
		}
	}
}
