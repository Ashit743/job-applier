package kafkaworker

import (
	"context"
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
	msgs []publishedMsg
}

func (o *oversizedOnceProducer) Publish(_ context.Context, topic, key string, value []byte) error {
	if topic == TopicJobsRaw {
		return errors.New("MESSAGE_TOO_LARGE: uncompressed_bytes=3729371")
	}
	o.msgs = append(o.msgs, publishedMsg{topic: topic, key: key, value: value})
	return nil
}

func TestMessageTooLargeRoutesCompactDLQ(t *testing.T) {
	prod := &oversizedOnceProducer{}
	runner := &fakeRunner{fn: func(req contracts.FetchBatchRequest) []contracts.FetchBatchResult {
		return []contracts.FetchBatchResult{{
			CommandID: "t-big", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse",
			CompanyName: "BigCo", Host: "boards-api.greenhouse.io", Status: contracts.StatusOK,
		}}
	}}
	p := &Processor{Runner: runner, Producer: prod, Cache: NewIdempotencyCache(time.Minute, 10)}
	raw, _ := json.Marshal(contracts.FetchBatchRequest{
		CommandID: "cmd-big", RunID: "r1",
		Targets: []contracts.FetchTarget{{CommandID: "t-big", TargetType: contracts.TargetATSBoard, SourceName: "greenhouse", Slug: "bigco"}},
	})
	if err := p.ProcessRecord(context.Background(), "boards-api.greenhouse.io", raw); err != nil {
		t.Fatalf("oversized message should route compact summary to DLQ and advance offset, got err=%v", err)
	}
	if len(prod.msgs) != 1 || prod.msgs[0].topic != TopicJobsDLQ {
		t.Fatalf("expected 1 compact DLQ message, got %+v", prod.msgs)
	}
}
