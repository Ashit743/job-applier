// Package jsonld fetches XML sitemaps (with ETag/Last-Modified 304 caching & known_urls skip)
// and parses schema.org JobPosting JSON-LD blocks embedded in career HTML pages.
package jsonld

import (
	"bytes"
	"context"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/ats"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/limiter"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/location"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/safenet"
)

var jsonldScriptRe = regexp.MustCompile(`(?is)<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>`)

// ExtractSitemapURLs parses either a <sitemapindex> or <urlset> XML document.
func ExtractSitemapURLs(xmlData []byte) (pageURLs, childSitemaps []string) {
	dec := xml.NewDecoder(bytes.NewReader(xmlData))
	rootName := ""
	inLoc := false
	for {
		tok, err := dec.Token()
		if err != nil {
			break
		}
		switch t := tok.(type) {
		case xml.StartElement:
			local := strings.ToLower(t.Name.Local)
			if rootName == "" {
				rootName = local
			}
			if local == "loc" {
				inLoc = true
			}
		case xml.EndElement:
			if strings.ToLower(t.Name.Local) == "loc" {
				inLoc = false
			}
		case xml.CharData:
			if !inLoc {
				continue
			}
			u := strings.TrimSpace(string(t))
			if u == "" {
				continue
			}
			low := strings.ToLower(u)
			if rootName == "sitemapindex" || (strings.Contains(low, "sitemap") && strings.HasSuffix(low, ".xml")) {
				childSitemaps = append(childSitemaps, u)
			} else {
				pageURLs = append(pageURLs, u)
			}
		}
	}
	return pageURLs, childSitemaps
}

func iterJobPostingNodes(v any, out *[]map[string]any) {
	switch node := v.(type) {
	case []any:
		for _, item := range node {
			iterJobPostingNodes(item, out)
		}
	case map[string]any:
		switch typ := node["@type"].(type) {
		case string:
			if strings.EqualFold(typ, "JobPosting") {
				*out = append(*out, node)
			}
		case []any:
			for _, item := range typ {
				if s, ok := item.(string); ok && strings.EqualFold(s, "JobPosting") {
					*out = append(*out, node)
					break
				}
			}
		}
		if g, ok := node["@graph"]; ok {
			iterJobPostingNodes(g, out)
		}
	}
}

func stringVal(v any) string {
	switch x := v.(type) {
	case string:
		return strings.TrimSpace(x)
	case float64:
		return strconv.FormatFloat(x, 'f', -1, 64)
	default:
		return ""
	}
}

func extractLocation(raw any) string {
	var list []any
	switch x := raw.(type) {
	case []any:
		list = x
	case map[string]any:
		list = []any{x}
	default:
		return ""
	}
	var out []string
	for i, entry := range list {
		if i >= 2 {
			break
		}
		m, ok := entry.(map[string]any)
		if !ok {
			continue
		}
		addr, ok := m["address"].(map[string]any)
		if !ok {
			continue
		}
		var parts []string
		for _, k := range []string{"addressLocality", "addressRegion", "addressCountry"} {
			if s := stringVal(addr[k]); s != "" {
				parts = append(parts, s)
			}
		}
		if len(parts) > 0 {
			out = append(out, strings.Join(parts, ", "))
		}
	}
	return strings.Join(out, " / ")
}

func extractSalary(raw any) string {
	m, ok := raw.(map[string]any)
	if !ok {
		return ""
	}
	curr := stringVal(m["currency"])
	if valObj, ok := m["value"].(map[string]any); ok {
		mn, mx, unit := stringVal(valObj["minValue"]), stringVal(valObj["maxValue"]), stringVal(valObj["unitText"])
		if mn != "" || mx != "" {
			return strings.TrimSpace(fmt.Sprintf("%s %s-%s %s", curr, mn, mx, unit))
		}
		return ""
	}
	if s := stringVal(m["value"]); s != "" {
		return strings.TrimSpace(curr + " " + s)
	}
	return ""
}

// ParseJobPostingJSONLD extracts schema.org JobPosting nodes from an HTML page.
func ParseJobPostingJSONLD(htmlText, pageURL, fallbackCompany string) []contracts.RawPosting {
	var out []contracts.RawPosting
	for _, match := range jsonldScriptRe.FindAllStringSubmatch(htmlText, -1) {
		raw := strings.TrimSpace(match[1])
		if raw == "" {
			continue
		}
		var parsed any
		if err := json.Unmarshal([]byte(raw), &parsed); err != nil {
			continue
		}
		var nodes []map[string]any
		iterJobPostingNodes(parsed, &nodes)
		for _, n := range nodes {
			title := stringVal(n["title"])
			if title == "" {
				continue
			}
			comp := fallbackCompany
			if org, ok := n["hiringOrganization"].(map[string]any); ok {
				if name := stringVal(org["name"]); name != "" {
					comp = name
				}
			} else if s := stringVal(n["hiringOrganization"]); s != "" {
				comp = s
			}
			loc := extractLocation(n["jobLocation"])
			jd := ats.StripHTML(stringVal(n["description"]))
			workMode := ats.InferWorkMode(loc, jd)
			if strings.EqualFold(stringVal(n["jobLocationType"]), "TELECOMMUTE") {
				workMode = "remote"
			}
			applyURL := stringVal(n["url"])
			if applyURL == "" {
				applyURL = pageURL
			}
			extID := ""
			if idObj, ok := n["identifier"].(map[string]any); ok {
				extID = stringVal(idObj["value"])
			}
			out = append(out, contracts.RawPosting{
				SchemaVersion:    contracts.Version,
				SourceName:       "sitemap_jsonld",
				ExternalID:       extID,
				CompanyName:      comp,
				Title:            title,
				Location:         loc,
				WorkMode:         workMode,
				ApplyURL:         applyURL,
				SourceURL:        pageURL,
				SalaryText:       extractSalary(n["baseSalary"]),
				JDRaw:            jd,
				ATSType:          "custom",
				DatePosted:       ats.ParseFlexibleTime(stringVal(n["datePosted"])),
				ValidThrough:     ats.ParseFlexibleTime(stringVal(n["validThrough"])),
				PrimaryApplyKind: "direct_ats",
			})
		}
	}
	return out
}

// Client fetches conditional XML sitemaps and extracts JobPosting JSON-LD pages.
type Client struct {
	httpClient *http.Client
	lim        *limiter.Limiter
	skipSafe   bool // unit-test-only flag for local httptest.NewServer
}

func New(opts ...func(*Client)) *Client {
	c := &Client{
		httpClient: safenet.NewClient(safenet.WithTimeout(20 * time.Second)),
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

func (c *Client) doGet(ctx context.Context, rawURL, allowedHost string, headers map[string]string) (*http.Response, error) {
	if c.skipSafe {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("User-Agent", "JobApplierLocal/1.0")
		for k, v := range headers {
			req.Header.Set(k, v)
		}
		return c.httpClient.Do(req)
	}
	return safenet.SafeGet(ctx, c.httpClient, rawURL, allowedHost, headers)
}

func isCandidateSitemapJobURL(u string) bool {
	low := strings.ToLower(u)
	if !strings.Contains(low, "/job/") {
		return false
	}
	if !strings.Contains(low, "bengaluru") && !strings.Contains(low, "bangalore") && !strings.Contains(low, "-blr") && !strings.Contains(low, "india") {
		return false
	}
	eng := []string{"software", "engineer", "developer", "backend", "python", "node", "sde", "platform", "full-stack", "fullstack"}
	hasEng := false
	for _, tok := range eng {
		if strings.Contains(low, tok) {
			hasEng = true
			break
		}
	}
	if !hasEng {
		return false
	}
	bad := []string{"principal", "staff-", "director", "manager", "intern", "lead-ai-ml", "machine-learning", "data-scientist", "-qa-", "sdet", "-net-"}
	for _, tok := range bad {
		if strings.Contains(low, tok) {
			return false
		}
	}
	return true
}

// Fetch executes a sitemap_jsonld FetchTarget with ETag/Last-Modified 304 and known_urls skip.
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
		SourceName:    "sitemap_jsonld",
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

	headers := map[string]string{}
	if target.ETag != "" {
		headers["If-None-Match"] = target.ETag
	}
	if target.LastModified != "" {
		headers["If-Modified-Since"] = target.LastModified
	}
	resp, err := c.doGet(ctx, target.URL, host, headers)
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "network_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusNotModified {
		res.Status = contracts.StatusNotModified
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}
	if resp.StatusCode == http.StatusTooManyRequests || resp.StatusCode == http.StatusForbidden {
		code := resp.StatusCode
		res.CooldownCode = &code
		res.CooldownHours = ats.CooldownHoursFromHeader(resp.Header.Get("Retry-After"))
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
	if resp.StatusCode != http.StatusOK {
		res.Status = contracts.StatusError
		res.ErrorType = "http_error"
		res.Error = fmt.Sprintf("%s returned HTTP %d", host, resp.StatusCode)
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	res.NewETag = resp.Header.Get("ETag")
	res.NewLastModified = resp.Header.Get("Last-Modified")
	smBody, err := io.ReadAll(io.LimitReader(resp.Body, ats.MaxBodyBytes))
	if err != nil {
		res.Status = contracts.StatusError
		res.ErrorType = "read_error"
		res.Error = err.Error()
		res.DurationMS = int(time.Since(start).Milliseconds())
		return res
	}

	pageURLs, childSitemaps := ExtractSitemapURLs(smBody)
	childrenFetched := 0
	for _, child := range childSitemaps {
		if childrenFetched >= 3 {
			break
		}
		low := strings.ToLower(child)
		if !strings.Contains(low, "job") && !strings.Contains(low, "career") && !strings.Contains(low, "position") && !strings.Contains(low, "en") {
			continue
		}
		childrenFetched++
		cr, cerr := c.doGet(ctx, child, host, nil)
		if cerr != nil {
			continue
		}
		if cr.StatusCode == http.StatusOK {
			if cb, rerr := io.ReadAll(io.LimitReader(cr.Body, ats.MaxBodyBytes)); rerr == nil {
				cp, _ := ExtractSitemapURLs(cb)
				pageURLs = append(pageURLs, cp...)
			}
		}
		cr.Body.Close()
	}

	known := make(map[string]struct{}, len(target.KnownURLs))
	for _, u := range target.KnownURLs {
		known[u] = struct{}{}
	}
	seen := make(map[string]struct{})
	var candidates []string
	for _, u := range pageURLs {
		u = strings.TrimSpace(u)
		if _, dup := seen[u]; dup {
			continue
		}
		seen[u] = struct{}{}
		if isCandidateSitemapJobURL(u) {
			candidates = append(candidates, u)
		}
	}
	res.RawFetched = len(candidates)

	maxPages := target.MaxPages
	if maxPages <= 0 || maxPages > 16 {
		maxPages = 16
	}
	fetched := 0
	for _, u := range candidates {
		if fetched >= maxPages || ctx.Err() != nil {
			break
		}
		base := strings.SplitN(u, "?", 2)[0]
		if _, ok := known[u]; ok {
			continue
		}
		if _, ok := known[base]; ok {
			continue
		}
		fetched++
		pr, perr := c.doGet(ctx, u, host, nil)
		if perr != nil {
			continue
		}
		if pr.StatusCode == http.StatusOK {
			if pb, rerr := io.ReadAll(io.LimitReader(pr.Body, ats.MaxBodyBytes)); rerr == nil {
				pageURL := pr.Request.URL.String()
				for _, p := range ParseJobPostingJSONLD(string(pb), pageURL, target.CompanyName) {
					p.CommandID = target.CommandID
					p.CompanyName = target.CompanyName
					if strings.TrimSpace(p.Location) == "" {
						p.Location = location.InferFromURL(pageURL)
					}
					if !location.AcceptedOrReview(p.Location, p.JDRaw) {
						continue
					}
					res.Postings = append(res.Postings, p)
				}
			}
		}
		pr.Body.Close()
	}

	res.DurationMS = int(time.Since(start).Milliseconds())
	return res
}
