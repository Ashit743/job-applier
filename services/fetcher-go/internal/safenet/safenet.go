// Package safenet builds SSRF-safe, redirect-checked, board-host-blocking HTTP clients.
// It mirrors Python's http_utils.safe_http_get() + NEVER_FETCH_HOSTS, and upgrades SSRF
// protection by checking the resolved IP inside net.Dialer.Control (no DNS-rebinding race).
package safenet

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"syscall"
	"time"
)

// Sentinel errors let callers inspect failures cleanly with errors.Is(err, safenet.ErrBlockedHost).
var (
	ErrInvalidScheme     = errors.New("safenet: URL must use http or https with a valid hostname")
	ErrBlockedHost       = errors.New("safenet: refusing to fetch restricted host")
	ErrNonPublicIP       = errors.New("safenet: refusing to connect to non-public IP address")
	ErrTooManyRedirects  = errors.New("safenet: too many redirects")
	ErrCrossHostRedirect = errors.New("safenet: refusing cross-host redirect")
)

// NeverFetchHosts mirrors backend/app/services/http_utils.py NEVER_FETCH_HOSTS verbatim.
// Entries ending with "." match as substrings (e.g. "indeed." matches indeed.com & in.indeed.com).
var NeverFetchHosts = []string{
	"linkedin.com",
	"naukri.com",
	"indeed.",
	"instahyre.com",
	"wellfound.com",
	"cutshort.io",
	"myworkdayjobs.com",
}

var (
	cgnatPrefix = netip.MustParsePrefix("100.64.0.0/10")
	// RFC 5737 / RFC 3849 / RFC 2544 non-public special-use ranges.
	reservedV4Prefixes = []netip.Prefix{
		netip.MustParsePrefix("192.0.2.0/24"),
		netip.MustParsePrefix("198.18.0.0/15"),
		netip.MustParsePrefix("198.51.100.0/24"),
		netip.MustParsePrefix("203.0.113.0/24"),
		netip.MustParsePrefix("240.0.0.0/4"),
	}
)

// IsBlockedHost returns true if rawURL is empty/unparseable or matches NeverFetchHosts.
func IsBlockedHost(rawURL string) bool {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return true
	}
	return isHostBlocked(strings.ToLower(u.Hostname()))
}

func isHostBlocked(host string) bool {
	host = strings.TrimRight(strings.ToLower(strings.TrimSpace(host)), ".")
	if host == "" {
		return true
	}
	if host == "localhost" || strings.HasSuffix(host, ".local") {
		return true
	}
	for _, pat := range NeverFetchHosts {
		if strings.HasSuffix(pat, ".") {
			if strings.Contains(host, pat) {
				return true
			}
		} else if host == pat || strings.HasSuffix(host, "."+pat) {
			return true
		}
	}
	return false
}

// IsPublicAddr reports whether addr is a globally routable public IP address.
// Calling Unmap() first ensures IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
// are checked under IPv4 rules instead of sneaking past loopback/private checks.
func IsPublicAddr(addr netip.Addr) bool {
	if !addr.IsValid() {
		return false
	}
	addr = addr.Unmap()
	if !addr.IsGlobalUnicast() {
		return false
	}
	if addr.IsLoopback() || addr.IsPrivate() || addr.IsLinkLocalUnicast() || addr.IsLinkLocalMulticast() || addr.IsMulticast() || addr.IsUnspecified() {
		return false
	}
	if addr.Is4() {
		if cgnatPrefix.Contains(addr) {
			return false
		}
		for _, p := range reservedV4Prefixes {
			if p.Contains(addr) {
				return false
			}
		}
	}
	return true
}

// DialControl is hooked into net.Dialer.Control so Go verifies the exact resolved IP
// right before connecting the TCP socket (eliminates TOCTOU DNS-rebinding races).
func DialControl(_network, address string, _ syscall.RawConn) error {
	ap, err := netip.ParseAddrPort(address)
	if err != nil {
		return fmt.Errorf("%w: unparseable address %q", ErrNonPublicIP, address)
	}
	if !IsPublicAddr(ap.Addr()) {
		return fmt.Errorf("%w: %s", ErrNonPublicIP, ap.Addr())
	}
	return nil
}

// ValidateURL verifies scheme, host blocklist, and optional same-host pinning.
func ValidateURL(rawURL, allowedHost string) (*url.URL, error) {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidScheme, err)
	}
	scheme := strings.ToLower(u.Scheme)
	host := strings.TrimRight(strings.ToLower(u.Hostname()), ".")
	if (scheme != "http" && scheme != "https") || host == "" {
		return nil, fmt.Errorf("%w: %q", ErrInvalidScheme, rawURL)
	}
	if isHostBlocked(host) {
		return nil, fmt.Errorf("%w: %s", ErrBlockedHost, host)
	}
	if allowedHost != "" && host != strings.TrimRight(strings.ToLower(allowedHost), ".") {
		return nil, fmt.Errorf("%w: got %s, want %s", ErrCrossHostRedirect, host, allowedHost)
	}
	// Literal IP URLs fail fast even before invoking the dialer.
	if ip, err := netip.ParseAddr(host); err == nil && !IsPublicAddr(ip) {
		return nil, fmt.Errorf("%w: %s", ErrNonPublicIP, ip)
	}
	return u, nil
}

type config struct {
	timeout      time.Duration
	maxRedirects int
	allowedHost  string
	userAgent    string
}

// Option configures NewClient (Go's idiomatic "functional options" pattern).
type Option func(*config)

func WithTimeout(d time.Duration) Option {
	return func(c *config) {
		if d > 0 {
			c.timeout = d
		}
	}
}

func WithMaxRedirects(n int) Option {
	return func(c *config) {
		if n >= 0 {
			c.maxRedirects = n
		}
	}
}

func WithAllowedHost(host string) Option {
	return func(c *config) {
		c.allowedHost = strings.TrimRight(strings.ToLower(strings.TrimSpace(host)), ".")
	}
}

func WithUserAgent(ua string) Option {
	return func(c *config) {
		if ua != "" {
			c.userAgent = ua
		}
	}
}

func buildCheckRedirect(maxRedirects int, allowedHost string) func(req *http.Request, via []*http.Request) error {
	return func(req *http.Request, via []*http.Request) error {
		if len(via) > maxRedirects {
			return fmt.Errorf("%w: exceeded %d hop(s)", ErrTooManyRedirects, maxRedirects)
		}
		if _, err := ValidateURL(req.URL.String(), allowedHost); err != nil {
			return err
		}
		return nil
	}
}

// NewClient builds a pooled, HTTP/2-capable, SSRF-safe *http.Client.
// Every redirect hop is validated by CheckRedirect, and every TCP dial is checked by DialControl.
func NewClient(opts ...Option) *http.Client {
	cfg := config{
		timeout:      20 * time.Second,
		maxRedirects: 4,
		userAgent:    "JobApplierLocal/1.0",
	}
	for _, opt := range opts {
		opt(&cfg)
	}

	dialer := &net.Dialer{
		Timeout:   10 * time.Second,
		KeepAlive: 30 * time.Second,
		Control:   DialControl,
	}

	transport := &http.Transport{
		DialContext:           dialer.DialContext,
		ForceAttemptHTTP2:     true,
		MaxIdleConns:          40,
		MaxIdleConnsPerHost:   4,
		IdleConnTimeout:       60 * time.Second,
		TLSHandshakeTimeout:   10 * time.Second,
		ResponseHeaderTimeout: cfg.timeout,
	}

	return &http.Client{
		Timeout:       cfg.timeout,
		Transport:     transport,
		CheckRedirect: buildCheckRedirect(cfg.maxRedirects, cfg.allowedHost),
	}
}

// SafeGet validates the target URL (plus optional same-host pinning) and executes a context-aware GET.
func SafeGet(ctx context.Context, client *http.Client, rawURL, allowedHost string, headers map[string]string) (*http.Response, error) {
	u, err := ValidateURL(rawURL, allowedHost)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", "JobApplierLocal/1.0")
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	return client.Do(req)
}
