package safenet

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"testing"
	"time"
)

func TestIsBlockedHost(t *testing.T) {
	cases := []struct {
		name string
		url  string
		want bool
	}{
		{"linkedin root", "https://www.linkedin.com/jobs/view/123", true},
		{"linkedin trailing dot", "https://www.linkedin.com./jobs/view/123", true},
		{"naukri", "https://naukri.com/job-listings", true},
		{"indeed india", "https://in.indeed.com/viewjob?jk=abc", true},
		{"indeed trailing dot", "https://in.indeed.com./viewjob?jk=abc", true},
		{"instahyre", "https://www.instahyre.com/job-1", true},
		{"wellfound", "https://wellfound.com/jobs/1", true},
		{"cutshort", "https://cutshort.io/job/1", true},
		{"workday tenant", "https://acme.wd5.myworkdayjobs.com/careers", true},
		{"workday trailing dot", "https://acme.wd5.myworkdayjobs.com./careers", true},
		{"localhost", "http://localhost:8000/api/health", true},
		{"localhost trailing dot", "http://localhost.:8000/api/health", true},
		{"dot local", "http://printer.local/status", true},
		{"dot local trailing dot", "http://printer.local./status", true},
		{"greenhouse allowed", "https://boards-api.greenhouse.io/v1/boards/stripe/jobs", false},
		{"eightfold allowed", "https://paypal.eightfold.ai/api/pcsx/search", false},
		{"amazon allowed", "https://www.amazon.jobs/en/search.json", false},
		{"malformed", "://bad", true},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := IsBlockedHost(tc.url); got != tc.want {
				t.Errorf("IsBlockedHost(%q) = %v, want %v", tc.url, got, tc.want)
			}
		})
	}
}

func TestIsPublicAddr(t *testing.T) {
	cases := []struct {
		ip   string
		want bool
	}{
		{"127.0.0.1", false},
		{"::1", false},
		{"::ffff:127.0.0.1", false},     // IPv4-mapped IPv6 loopback must be blocked
		{"::ffff:169.254.169.254", false}, // cloud metadata mapped into IPv6
		{"10.0.0.5", false},
		{"172.16.10.2", false},
		{"192.168.1.1", false},
		{"169.254.169.254", false},
		{"100.64.0.1", false},
		{"0.0.0.0", false},
		{"8.8.8.8", true},
		{"1.1.1.1", true},
		{"2606:4700:4700::1111", true},
	}

	for _, tc := range cases {
		t.Run(tc.ip, func(t *testing.T) {
			addr := netip.MustParseAddr(tc.ip)
			if got := IsPublicAddr(addr); got != tc.want {
				t.Errorf("IsPublicAddr(%q) = %v, want %v", tc.ip, got, tc.want)
			}
		})
	}
}

func TestNewClientBlocksLoopbackAtDialLevel(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer srv.Close()

	// Production NewClient has zero backdoors: dialing 127.0.0.1 must fail with ErrNonPublicIP.
	client := NewClient(WithTimeout(2 * time.Second))
	ctx := context.Background()
	resp, err := client.Get(srv.URL)
	if err == nil {
		resp.Body.Close()
		t.Fatalf("expected DialControl to block %s, got HTTP %d", srv.URL, resp.StatusCode)
	}
	if !errors.Is(err, ErrNonPublicIP) {
		t.Fatalf("expected ErrNonPublicIP, got: %v", err)
	}

	// SafeGet also rejects restricted URLs (including trailing-dot FQDNs) before opening any socket.
	if _, err := SafeGet(ctx, client, "https://www.linkedin.com/jobs/view/1", "", nil); !errors.Is(err, ErrBlockedHost) {
		t.Fatalf("expected ErrBlockedHost, got: %v", err)
	}
	if _, err := SafeGet(ctx, client, "https://linkedin.com./jobs/view/1", "", nil); !errors.Is(err, ErrBlockedHost) {
		t.Fatalf("expected ErrBlockedHost for trailing dot, got: %v", err)
	}
	if _, err := SafeGet(ctx, client, "https://acme.myworkdayjobs.com./job/1", "", nil); !errors.Is(err, ErrBlockedHost) {
		t.Fatalf("expected ErrBlockedHost for workday trailing dot, got: %v", err)
	}
	if _, err := ValidateURL("http://127.0.0.1./secret", ""); !errors.Is(err, ErrNonPublicIP) {
		t.Fatalf("expected ErrNonPublicIP for loopback trailing dot, got: %v", err)
	}
	if _, err := SafeGet(ctx, client, "ftp://example.com/file", "", nil); !errors.Is(err, ErrInvalidScheme) {
		t.Fatalf("expected ErrInvalidScheme, got: %v", err)
	}
}

func TestCheckRedirectRules(t *testing.T) {
	mustURL := func(raw string) *http.Request {
		r, err := http.NewRequest(http.MethodGet, raw, nil)
		if err != nil {
			t.Fatalf("bad URL %q: %v", raw, err)
		}
		return r
	}

	// 1. Blocked board host on redirect hop
	cr := buildCheckRedirect(4, "")
	err := cr(mustURL("https://www.linkedin.com/jobs/1"), []*http.Request{mustURL("https://example.com/start")})
	if !errors.Is(err, ErrBlockedHost) {
		t.Fatalf("expected ErrBlockedHost on redirect, got %v", err)
	}

	// 2. Literal loopback IP on redirect hop
	err = cr(mustURL("http://127.0.0.1:8000/internal"), []*http.Request{mustURL("https://example.com/start")})
	if !errors.Is(err, ErrNonPublicIP) {
		t.Fatalf("expected ErrNonPublicIP on redirect, got %v", err)
	}

	// 3. Too many redirects
	via := []*http.Request{
		mustURL("https://example.com/1"),
		mustURL("https://example.com/2"),
		mustURL("https://example.com/3"),
	}
	err = buildCheckRedirect(2, "")(mustURL("https://example.com/4"), via)
	if !errors.Is(err, ErrTooManyRedirects) {
		t.Fatalf("expected ErrTooManyRedirects, got %v", err)
	}

	// 4. Same-host pinning (used for sitemap_jsonld)
	pinned := buildCheckRedirect(4, "jobs.intuit.com")
	if err := pinned(mustURL("https://jobs.intuit.com/sitemap2.xml"), []*http.Request{mustURL("https://jobs.intuit.com/sitemap.xml")}); err != nil {
		t.Fatalf("expected same-host redirect allowed, got %v", err)
	}
	if err := pinned(mustURL("https://jobs.intuit.com./sitemap2.xml"), []*http.Request{mustURL("https://jobs.intuit.com/sitemap.xml")}); err != nil {
		t.Fatalf("expected same-host trailing-dot redirect allowed, got %v", err)
	}
	if err := pinned(mustURL("https://evil.example/sitemap.xml"), []*http.Request{mustURL("https://jobs.intuit.com/sitemap.xml")}); !errors.Is(err, ErrCrossHostRedirect) {
		t.Fatalf("expected ErrCrossHostRedirect, got %v", err)
	}
}
