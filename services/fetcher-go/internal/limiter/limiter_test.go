package limiter

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestEightfoldHostsAndPortalTarget(t *testing.T) {
	cases := []struct {
		url     string
		company string
		wantEF  bool
		wantDom string
		wantOK  bool
	}{
		{"https://paypal.eightfold.ai/careers/job/123", "PayPal", true, "paypal.com", true},
		{"https://apply.careers.microsoft.com/careers/job/1", "Microsoft", true, "microsoft.com", true},
		{"https://careers.qualcomm.com/careers/job/99", "Qualcomm", true, "qualcomm.com", true},
		{"https://jobs.kraftheinz.com/careers/job/42", "Kraft Heinz", true, "kraftheinz.com", true},
		{"https://app.eightfold.ai/careers/job/7", "Eightfold.ai", true, "eightfold.ai", true},
		{"https://app.eightfold.ai/careers/job/8", "Qualitrol", true, "ralliant.com", true},
		{"https://boards-api.greenhouse.io/v1/boards/stripe/jobs", "Stripe", false, "", false},
	}

	for _, tc := range cases {
		t.Run(tc.company, func(t *testing.T) {
			if got := IsEightfoldHost(tc.url); got != tc.wantEF {
				t.Errorf("IsEightfoldHost(%q) = %v, want %v", tc.url, got, tc.wantEF)
			}
			_, dom, ok := EightfoldPortalTarget(tc.url, tc.company)
			if ok != tc.wantOK || dom != tc.wantDom {
				t.Errorf("EightfoldPortalTarget(%q, %q) = (dom=%q, ok=%v), want (dom=%q, ok=%v)", tc.url, tc.company, dom, ok, tc.wantDom, tc.wantOK)
			}
		})
	}
}

func TestGlobalAndPerHostConcurrencyCaps(t *testing.T) {
	lim := New(
		WithGlobalLimit(4),
		WithDefaultPerHost(2),
		WithSleep(func(context.Context, time.Duration) error { return nil }),
	)

	var inFlightGlobal atomic.Int32
	var maxGlobal atomic.Int32
	var inFlightHost atomic.Int32
	var maxHost atomic.Int32

	updateMax := func(dst *atomic.Int32, val int32) {
		for {
			cur := dst.Load()
			if val <= cur || dst.CompareAndSwap(cur, val) {
				return
			}
		}
	}

	var wg sync.WaitGroup
	hosts := []string{"a.example", "a.example", "a.example", "b.example", "c.example", "d.example", "e.example", "a.example"}
	for _, h := range hosts {
		wg.Add(1)
		go func(host string) {
			defer wg.Done()
			release, err := lim.Acquire(context.Background(), host)
			if err != nil {
				t.Errorf("Acquire(%s) failed: %v", host, err)
				return
			}
			defer release()
			defer release() // double-release must be harmless thanks to sync.Once

			g := inFlightGlobal.Add(1)
			updateMax(&maxGlobal, g)
			if host == "a.example" {
				hc := inFlightHost.Add(1)
				updateMax(&maxHost, hc)
				time.Sleep(15 * time.Millisecond)
				inFlightHost.Add(-1)
			} else {
				time.Sleep(15 * time.Millisecond)
			}
			inFlightGlobal.Add(-1)
		}(h)
	}
	wg.Wait()

	if maxGlobal.Load() > 4 {
		t.Fatalf("global cap violated: max=%d > 4", maxGlobal.Load())
	}
	if maxHost.Load() > 2 {
		t.Fatalf("per-host cap violated: max=%d > 2", maxHost.Load())
	}
}

func TestEightfoldJitterPacingDeterministic(t *testing.T) {
	now := time.Date(2026, 12, 27, 4, 0, 0, 0, time.UTC)
	var sleeps []time.Duration

	lim := New(
		WithClock(func() time.Time { return now }),
		WithJitterFunc(func(_, _ time.Duration) time.Duration { return 3250 * time.Millisecond }),
		WithSleep(func(_ context.Context, d time.Duration) error {
			sleeps = append(sleeps, d)
			now = now.Add(d)
			return nil
		}),
	)

	// 1st call to Kraft Heinz: no sleep
	rel1, err := lim.Acquire(context.Background(), "https://jobs.kraftheinz.com/careers/job/1")
	if err != nil {
		t.Fatalf("acquire 1: %v", err)
	}
	now = now.Add(100 * time.Millisecond)
	rel1()

	// 2nd immediate call to SAME Eightfold host: sleeps exact gap (3.25s)
	rel2, err := lim.Acquire(context.Background(), "https://jobs.kraftheinz.com/careers/job/2")
	if err != nil {
		t.Fatalf("acquire 2: %v", err)
	}
	rel2()

	// 1st call to DIFFERENT Eightfold host: independent timer, no sleep
	rel3, err := lim.Acquire(context.Background(), "https://paypal.eightfold.ai/careers/job/9")
	if err != nil {
		t.Fatalf("acquire 3: %v", err)
	}
	rel3()

	if len(sleeps) != 1 || sleeps[0] != 3250*time.Millisecond {
		t.Fatalf("expected exactly one 3.25s sleep, got %v", sleeps)
	}
}

func TestAcquireCancellationReleasesHostSlot(t *testing.T) {
	lim := New(WithGlobalLimit(1), WithDefaultPerHost(1))

	// Hold the single slot for "busy.example".
	rel, err := lim.Acquire(context.Background(), "busy.example")
	if err != nil {
		t.Fatalf("initial acquire: %v", err)
	}

	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()
	if _, err := lim.Acquire(ctx, "busy.example"); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("expected DeadlineExceeded, got %v", err)
	}
	rel()

	// Slot must still be usable after a cancelled waiter.
	rel2, err := lim.Acquire(context.Background(), "busy.example")
	if err != nil {
		t.Fatalf("re-acquire after cancel failed: %v", err)
	}
	rel2()
}
