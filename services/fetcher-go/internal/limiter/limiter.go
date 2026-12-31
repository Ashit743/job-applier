// Package limiter enforces bounded global + per-host concurrency and strict Eightfold pacing.
// It unifies Python's HostRateLimiter (asyncio) and SyncHostPacer (threading.Lock) into one
// context-aware Go primitive backed by buffered channels and per-host timing.
package limiter

import (
	"context"
	"math/rand/v2"
	"net/url"
	"strings"
	"sync"
	"time"
)

// EightfoldHosts mirrors backend/app/services/http_utils.py EIGHTFOLD_HOSTS verbatim.
var EightfoldHosts = []string{
	"eightfold.ai",
	"apply.careers.microsoft.com",
	"careers.qualcomm.com",
	"jobs.kraftheinz.com",
}

// PortalDomain maps an Eightfold host pattern to its PCSX query domain.
type PortalDomain struct {
	HostPattern string
	Domain      string
}

// EightfoldPortalDomains matches Python's http_utils.EIGHTFOLD_PORTAL_DOMAINS (12 unique pairs).
var EightfoldPortalDomains = []PortalDomain{
	{"apply.careers.microsoft.com", "microsoft.com"},
	{"paypal.eightfold.ai", "paypal.com"},
	{"morganstanley.eightfold.ai", "morganstanley.com"},
	{"nvidia.eightfold.ai", "nvidia.com"},
	{"careers.qualcomm.com", "qualcomm.com"},
	{"app.eightfold.ai", "eightfold.ai"},
	{"dolby.eightfold.ai", "dolby.com"},
	{"jobs.kraftheinz.com", "kraftheinz.com"},
	{"vodafone.eightfold.ai", "vodafone.com"},
	{"dexcom.eightfold.ai", "dexcom.com"},
	{"astrazeneca.eightfold.ai", "astrazeneca.com"},
	{"eaton.eightfold.ai", "eaton.com"},
}

// HostName normalizes a raw hostname or full URL into a lowercase host without port.
func HostName(hostOrURL string) string {
	raw := strings.ToLower(strings.TrimSpace(hostOrURL))
	if raw == "" {
		return ""
	}
	if strings.Contains(raw, "://") {
		u, err := url.Parse(raw)
		if err != nil {
			return ""
		}
		return strings.ToLower(u.Hostname())
	}
	// Strip any path and optional port.
	raw = strings.SplitN(raw, "/", 2)[0]
	raw = strings.SplitN(raw, ":", 2)[0]
	return raw
}

// IsEightfoldHost reports whether hostOrURL targets shared Eightfold PCSX infrastructure.
func IsEightfoldHost(hostOrURL string) bool {
	host := HostName(hostOrURL)
	if host == "" {
		return false
	}
	for _, pat := range EightfoldHosts {
		if host == pat || strings.HasSuffix(host, "."+pat) {
			return true
		}
	}
	return false
}

// EightfoldPortalTarget resolves an Eightfold posting URL to (baseURL, pcsxDomain, ok).
func EightfoldPortalTarget(applyURL, companyName string) (baseURL, domain string, ok bool) {
	host := HostName(applyURL)
	if host == "" {
		return "", "", false
	}
	for _, pd := range EightfoldPortalDomains {
		if host == pd.HostPattern || strings.HasSuffix(host, "."+pd.HostPattern) {
			if pd.HostPattern == "app.eightfold.ai" && strings.Contains(strings.ToLower(companyName), "qualitrol") {
				return "https://" + pd.HostPattern, "ralliant.com", true
			}
			return "https://" + pd.HostPattern, pd.Domain, true
		}
	}
	return "", "", false
}

// Limiter bounds global in-flight requests, per-host concurrency, and Eightfold jitter gaps.
// Zero-byte buffered channels (`chan struct{}`) act as semaphores.
type Limiter struct {
	globalSem        chan struct{}
	defaultPerHost   int
	jitterMin        time.Duration
	jitterMax        time.Duration
	perHostOverrides map[string]int

	mu       sync.Mutex
	hostSems map[string]chan struct{}
	lastDone map[string]time.Time

	clockFn  func() time.Time
	sleepFn  func(context.Context, time.Duration) error
	jitterFn func(min, max time.Duration) time.Duration
}

// Option customizes a Limiter using Go's functional options pattern.
type Option func(*Limiter)

func WithGlobalLimit(n int) Option {
	return func(l *Limiter) {
		if n > 0 {
			l.globalSem = make(chan struct{}, n)
		}
	}
}

func WithDefaultPerHost(n int) Option {
	return func(l *Limiter) {
		if n > 0 {
			l.defaultPerHost = n
		}
	}
}

func WithEightfoldJitter(min, max time.Duration) Option {
	return func(l *Limiter) {
		if min >= 0 && max >= min {
			l.jitterMin = min
			l.jitterMax = max
		}
	}
}

func WithHostOverride(host string, limit int) Option {
	return func(l *Limiter) {
		h := HostName(host)
		if h != "" && limit > 0 {
			l.perHostOverrides[h] = limit
		}
	}
}

func WithClock(fn func() time.Time) Option {
	return func(l *Limiter) {
		if fn != nil {
			l.clockFn = fn
		}
	}
}

func WithSleep(fn func(context.Context, time.Duration) error) Option {
	return func(l *Limiter) {
		if fn != nil {
			l.sleepFn = fn
		}
	}
}

func WithJitterFunc(fn func(min, max time.Duration) time.Duration) Option {
	return func(l *Limiter) {
		if fn != nil {
			l.jitterFn = fn
		}
	}
}

func defaultContextSleep(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return nil
	}
	// Use NewTimer + Stop rather than time.After so cancelled waits don't leak timers.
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
	span := max - min
	return min + time.Duration(rand.Int64N(int64(span)+1))
}

// New constructs a Limiter matching Python's defaults: 14 global, 2/host, 1/Eightfold + 2.5-4.5s gap.
func New(opts ...Option) *Limiter {
	l := &Limiter{
		globalSem:        make(chan struct{}, 14),
		defaultPerHost:   2,
		jitterMin:        2500 * time.Millisecond,
		jitterMax:        4500 * time.Millisecond,
		perHostOverrides: make(map[string]int),
		hostSems:         make(map[string]chan struct{}),
		lastDone:         make(map[string]time.Time),
		clockFn:          time.Now,
		sleepFn:          defaultContextSleep,
		jitterFn:         defaultJitter,
	}
	for _, opt := range opts {
		opt(l)
	}
	return l
}

// bucketKeyForHost groups all *.eightfold.ai tenants into a single shared concurrency=1
// pacing bucket to stop cross-tenant bursts against shared Eightfold PCSX infrastructure.
func bucketKeyForHost(host string) string {
	h := HostName(host)
	if h == "eightfold.ai" || strings.HasSuffix(h, ".eightfold.ai") {
		return "*.eightfold.ai"
	}
	return h
}

// LimitForHost returns the effective concurrency cap for host.
func (l *Limiter) LimitForHost(host string) int {
	h := HostName(host)
	if n, ok := l.perHostOverrides[h]; ok {
		return n
	}
	if IsEightfoldHost(h) {
		return 1
	}
	return l.defaultPerHost
}

func (l *Limiter) getHostSem(bucket string) chan struct{} {
	l.mu.Lock()
	defer l.mu.Unlock()
	if sem, ok := l.hostSems[bucket]; ok {
		return sem
	}
	sem := make(chan struct{}, l.LimitForHost(bucket))
	l.hostSems[bucket] = sem
	return sem
}

// Acquire waits for per-host slot -> Eightfold pacing gap -> global slot.
// Sleeping happens BEFORE grabbing the global slot so paced hosts never starve other boards.
// Callers MUST invoke the returned release func (typically with `defer release()`).
func (l *Limiter) Acquire(ctx context.Context, hostOrURL string) (func(), error) {
	host := HostName(hostOrURL)
	bucket := bucketKeyForHost(host)
	hostSem := l.getHostSem(bucket)

	// Step 1: per-host semaphore (shared "*.eightfold.ai" bucket for *.eightfold.ai hosts)
	select {
	case hostSem <- struct{}{}:
	case <-ctx.Done():
		return nil, ctx.Err()
	}

	// Step 2: Eightfold pacing (mutex held ONLY to read timestamp, never while sleeping!)
	isEF := IsEightfoldHost(host)
	if isEF {
		l.mu.Lock()
		last, seen := l.lastDone[bucket]
		l.mu.Unlock()
		if seen {
			targetGap := l.jitterFn(l.jitterMin, l.jitterMax)
			remaining := targetGap - l.clockFn().Sub(last)
			if remaining > 0 {
				if err := l.sleepFn(ctx, remaining); err != nil {
					<-hostSem // return host slot on cancel so we never leak capacity
					return nil, err
				}
			}
		}
	}

	// Step 3: global semaphore
	select {
	case l.globalSem <- struct{}{}:
	case <-ctx.Done():
		<-hostSem
		return nil, ctx.Err()
	}

	var once sync.Once
	release := func() {
		once.Do(func() {
			if isEF {
				// Record completion BEFORE releasing hostSem so the next waiter sees it cleanly.
				l.mu.Lock()
				l.lastDone[bucket] = l.clockFn()
				l.mu.Unlock()
			}
			<-l.globalSem
			<-hostSem
		})
	}
	return release, nil
}
