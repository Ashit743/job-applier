package kafkaworker

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
)

type publishedMsg struct {
	topic string
	key   string
	value []byte
}

type fakeProducer struct {
	msgs []publishedMsg
	err  error
}

func (f *fakeProducer) Publish(_ context.Context, topic, key string, value []byte) error {
	if f.err != nil {
		return f.err
	}
	f.msgs = append(f.msgs, publishedMsg{topic: topic, key: key, value: value})
	return nil
}

type fakeRunner struct {
	calls atomic.Int32
	fn    func(req contracts.FetchBatchRequest) []contracts.FetchBatchResult
}

func (r *fakeRunner) RunBatch(_ context.Context, req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
	r.calls.Add(1)
	return r.fn(req)
}

func TestPoisonMessageRoutesToDLQ(t *testing.T) {
	prod := &fakeProducer{}
	runner := &fakeRunner{}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}

	if err := p.ProcessRecord(context.Background(), "bad-key", []byte(`{not valid json`)); err != nil {
		t.Fatalf("poison message should route to DLQ cleanly, got err=%v", err)
	}
	if len(prod.msgs) != 1 || prod.msgs[0].topic != TopicJobsDLQ {
		t.Fatalf("expected 1 DLQ message, got %+v", prod.msgs)
	}
	var env DLQEnvelope
	if err := json.Unmarshal(prod.msgs[0].value, &env); err != nil {
		t.Fatalf("unmarshal DLQ envelope: %v", err)
	}
	if env.OriginalTopic != TopicSyncRequested || env.OriginalKey != "bad-key" {
		t.Errorf("unexpected DLQ envelope: %+v", env)
	}
	if runner.calls.Load() != 0 {
		t.Errorf("runner must not run on poison messages")
	}
}

func TestPublishesRawAndHealthAndDeduplicatesCommandID(t *testing.T) {
	prod := &fakeProducer{}
	runner := &fakeRunner{fn: func(req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
		return []contracts.FetchBatchResult{{
			CommandID:   req.Targets[0].CommandID,
			TargetType:  req.Targets[0].TargetType,
			SourceName:  "greenhouse",
			CompanyName: "Stripe",
			Host:        "boards-api.greenhouse.io",
			Status:      contracts.StatusOK,
			RawFetched:  2,
		}}
	}}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}

	req := contracts.FetchBatchRequest{
		SchemaVersion: contracts.Version,
		CommandID:     "cmd-dup-1",
		RunID:         "run-9",
		Targets: []contracts.FetchTarget{{
			CommandID:   "t-1",
			TargetType:  contracts.TargetATSBoard,
			SourceName:  "greenhouse",
			CompanyName: "Stripe",
			Host:        "boards-api.greenhouse.io",
			Slug:        "stripe",
		}},
	}
	raw, _ := json.Marshal(req)

	// 1st delivery publishes jobs.raw (key="stripe") + fetch.events (key="run-9")
	if err := p.ProcessRecord(context.Background(), "boards-api.greenhouse.io", raw); err != nil {
		t.Fatalf("first delivery failed: %v", err)
	}
	if len(prod.msgs) != 2 || prod.msgs[0].topic != TopicJobsRaw || prod.msgs[0].key != "stripe" || prod.msgs[1].topic != TopicFetchEvents {
		t.Fatalf("unexpected published messages: %+v", prod.msgs)
	}

	// 2nd delivery with same command_id is skipped idempotently
	if err := p.ProcessRecord(context.Background(), "boards-api.greenhouse.io", raw); err != nil {
		t.Fatalf("duplicate delivery failed: %v", err)
	}
	if runner.calls.Load() != 1 || len(prod.msgs) != 2 {
		t.Fatalf("expected idempotent skip (1 call, 2 msgs), got calls=%d msgs=%d", runner.calls.Load(), len(prod.msgs))
	}
}

func TestBrokerPublishFailurePreventsCommit(t *testing.T) {
	prod := &fakeProducer{err: errors.New("broker unavailable")}
	runner := &fakeRunner{fn: func(req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
		return []contracts.FetchBatchResult{{CommandID: "t1", TargetType: contracts.TargetATSBoard, Status: contracts.StatusOK}}
	}}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}

	raw, _ := json.Marshal(contracts.FetchBatchRequest{
		CommandID: "cmd-fail", RunID: "r1",
		Targets: []contracts.FetchTarget{{CommandID: "t1", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", Slug: "acme"}},
	})
	if err := p.ProcessRecord(context.Background(), "k", raw); err == nil {
		t.Fatal("expected error when broker publish fails so offset is NOT committed")
	}
	if p.Cache.Has("cmd-fail") {
		t.Fatal("must not mark command_id processed when publish failed")
	}
}

type oversizedOnceProducer struct {
	msgs            []publishedMsg
	rejectSmallRaw  bool
	sawLargeJobsRaw bool
}

func (o *oversizedOnceProducer) Publish(_ context.Context, topic, key string, value []byte) error {
	if topic == TopicJobsRaw {
		if !o.sawLargeJobsRaw {
			o.sawLargeJobsRaw = true
			return errors.New("MESSAGE_TOO_LARGE: uncompressed_bytes=3729371")
		}
		if o.rejectSmallRaw {
			return errors.New("transient broker error on compact result")
		}
	}
	o.msgs = append(o.msgs, publishedMsg{topic: topic, key: key, value: value})
	return nil
}

func TestOversizedPoisonDLQTruncatesWithSHA256(t *testing.T) {
	prod := &fakeProducer{}
	runner := &fakeRunner{}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}

	// 300 KiB invalid JSON with multibyte UTF-8 right around 256 KiB boundary.
	raw := append(bytes.Repeat([]byte("x"), MaxDLQRawPayloadBytes-1), []byte("é")...)
	raw = append(raw, bytes.Repeat([]byte("y"), 40*1024)...)
	wantSum := sha256.Sum256(raw)
	wantHex := hex.EncodeToString(wantSum[:])

	if err := p.ProcessRecord(context.Background(), "huge-poison", raw); err != nil {
		t.Fatalf("oversized poison message should route to DLQ cleanly, got err=%v", err)
	}
	if len(prod.msgs) != 1 || prod.msgs[0].topic != TopicJobsDLQ {
		t.Fatalf("expected 1 DLQ message, got %d", len(prod.msgs))
	}
	var env DLQEnvelope
	if err := json.Unmarshal(prod.msgs[0].value, &env); err != nil {
		t.Fatalf("unmarshal DLQ envelope: %v", err)
	}
	if len(env.RawPayload) > MaxDLQRawPayloadBytes {
		t.Fatalf("expected RawPayload <= %d bytes, got %d", MaxDLQRawPayloadBytes, len(env.RawPayload))
	}
	if len(env.RawPayload) != MaxDLQRawPayloadBytes-1 {
		t.Fatalf("expected clean UTF-8 truncation at %d bytes, got %d", MaxDLQRawPayloadBytes-1, len(env.RawPayload))
	}
	if env.OriginalSizeBytes != len(raw) {
		t.Fatalf("OriginalSizeBytes = %d, want %d", env.OriginalSizeBytes, len(raw))
	}
	if env.SHA256 != wantHex {
		t.Fatalf("SHA256 = %s, want %s", env.SHA256, wantHex)
	}
}

func TestMessageTooLargeRoutesCompactDLQAndJobsRawError(t *testing.T) {
	prod := &oversizedOnceProducer{}
	runner := &fakeRunner{fn: func(req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
		return []contracts.FetchBatchResult{{
			CommandID: "t-big", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse",
			CompanyName: "BigCo", Host: "boards-api.greenhouse.io", Status: contracts.StatusOK,
			RawFetched: 4200, DurationMS: 912,
		}}
	}}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}
	raw, _ := json.Marshal(contracts.FetchBatchRequest{
		CommandID: "cmd-big", RunID: "r1",
		Targets: []contracts.FetchTarget{{CommandID: "t-big", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", Slug: "bigco"}},
	})
	if err := p.ProcessRecord(context.Background(), "boards-api.greenhouse.io", raw); err != nil {
		t.Fatalf("oversized message should route compact summary to DLQ and emit compact jobs.raw error, got err=%v", err)
	}
	if len(prod.msgs) != 3 {
		t.Fatalf("expected 3 messages (dlq + compact jobs.raw + fetch.events), got %d: %+v", len(prod.msgs), prod.msgs)
	}
	if prod.msgs[0].topic != TopicJobsDLQ || prod.msgs[1].topic != TopicJobsRaw || prod.msgs[2].topic != TopicFetchEvents {
		t.Fatalf("unexpected topic sequence: %s, %s, %s", prod.msgs[0].topic, prod.msgs[1].topic, prod.msgs[2].topic)
	}
	var compact contracts.FetchBatchResult
	if err := json.Unmarshal(prod.msgs[1].value, &compact); err != nil {
		t.Fatalf("unmarshal compact jobs.raw error: %v", err)
	}
	if compact.Status != contracts.StatusError || compact.ErrorType != "message_too_large" || compact.Postings == nil || len(compact.Postings) != 0 {
		t.Fatalf("unexpected compact result: %+v", compact)
	}
	if compact.RunID != "r1" || compact.CommandID != "t-big" || compact.TargetType != contracts.TargetATSBoard ||
		compact.SourceName != "greenhouse" || compact.CompanyName != "BigCo" || compact.Host != "boards-api.greenhouse.io" ||
		compact.RawFetched != 4200 || compact.DurationMS != 912 {
		t.Fatalf("compact result lost metadata: %+v", compact)
	}

	// If publishing the compact jobs.raw error fails transiently, ProcessRecord MUST return error so offset is not committed.
	failProd := &oversizedOnceProducer{rejectSmallRaw: true}
	p2 := &Processor{Runner: runner, Producer: failProd, Cache: NewIdempotencyCache(time.Minute, 10)}
	if err := p2.ProcessRecord(context.Background(), "boards-api.greenhouse.io", raw); err == nil {
		t.Fatal("expected error when compact jobs.raw error publish fails")
	}
	if p2.Cache.Has("cmd-big") {
		t.Fatal("must not mark command_id processed when compact jobs.raw publish fails")
	}
}

func TestIdempotencyCacheFIFOEviction(t *testing.T) {
	now := time.Date(2026, 12, 27, 12, 0, 0, 0, time.UTC)
	cache := NewIdempotencyCache(30*time.Minute, 3)
	cache.clockFn = func() time.Time { return now }

	cache.Mark("k1")
	cache.Mark("k2")
	cache.Mark("k3")
	cache.Mark("k4") // must evict oldest (k1)

	if cache.Has("k1") {
		t.Fatal("expected oldest key k1 to be evicted")
	}
	for _, k := range []string{"k2", "k3", "k4"} {
		if !cache.Has(k) {
			t.Fatalf("expected %s to remain in cache", k)
		}
	}

	// Re-marking k2 moves it to newest; inserting k5 must evict k3.
	cache.Mark("k2")
	cache.Mark("k5")
	if cache.Has("k3") {
		t.Fatal("expected k3 to be evicted after k2 was refreshed")
	}
	for _, k := range []string{"k2", "k4", "k5"} {
		if !cache.Has(k) {
			t.Fatalf("expected %s to remain in cache", k)
		}
	}
}
