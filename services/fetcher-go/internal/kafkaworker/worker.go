// Package kafkaworker runs the Phase 2 Redpanda/Kafka consumer loop for fetcher-go.
// Guarantees: manual offset commits, TTL command_id idempotency, bounded retries, and DLQ routing.
package kafkaworker

import (
	"bytes"
	"container/list"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf8"

	"github.com/twmb/franz-go/pkg/kgo"

	"github.com/Ashit743/job-applier/services/fetcher-go/internal/contracts"
	"github.com/Ashit743/job-applier/services/fetcher-go/internal/worker"
)

const (
	TopicSyncRequested    = "sync.requested"
	TopicJobsRaw          = "jobs.raw"
	TopicFetchEvents      = "fetch.events"
	TopicJobsDLQ          = "jobs.dlq"
	MaxDLQRawPayloadBytes = 256 * 1024 // 256 KiB cap keeps poison envelopes well under the 2 MB jobs.dlq topic limit
)

// DLQEnvelope wraps poison or permanently-failed messages with diagnostic metadata.
type DLQEnvelope struct {
	EventID           string    `json:"event_id"`
	OriginalTopic     string    `json:"original_topic"`
	OriginalKey       string    `json:"original_key"`
	Reason            string    `json:"reason"`
	Attempts          int       `json:"attempts"`
	OriginalSizeBytes int       `json:"original_size_bytes"`
	SHA256            string    `json:"sha256"`
	RawPayload        string    `json:"raw_payload"`
	OccurredAt        time.Time `json:"occurred_at"`
}

// Producer abstracts Kafka message publishing so unit tests run 100% offline.
type Producer interface {
	Publish(ctx context.Context, topic, key string, value []byte) error
}

// BatchRunner abstracts worker.Dispatcher.RunBatch for deterministic offline tests.
type BatchRunner interface {
	RunBatch(ctx context.Context, req contracts.FetchBatchRequest) []contracts.FetchBatchResult
}

type cacheEntry struct {
	key string
	exp time.Time
}

// IdempotencyCache tracks recently processed command_ids so redeliveries skip duplicate fetches.
// Eviction is strict FIFO (oldest inserted/marked key first) once expired entries are pruned.
type IdempotencyCache struct {
	mu      sync.Mutex
	ttl     time.Duration
	maxSize int
	seen    map[string]*list.Element
	order   *list.List
	clockFn func() time.Time
}

func NewIdempotencyCache(ttl time.Duration, maxSize int) *IdempotencyCache {
	if ttl <= 0 {
		ttl = 30 * time.Minute
	}
	if maxSize <= 0 {
		maxSize = 5000
	}
	return &IdempotencyCache{
		ttl:     ttl,
		maxSize: maxSize,
		seen:    make(map[string]*list.Element),
		order:   list.New(),
		clockFn: time.Now,
	}
}

func (c *IdempotencyCache) Has(key string) bool {
	if key == "" {
		return false
	}
	now := c.clockFn()
	c.mu.Lock()
	defer c.mu.Unlock()
	if elem, ok := c.seen[key]; ok {
		entry := elem.Value.(*cacheEntry)
		if now.Before(entry.exp) {
			return true
		}
		c.order.Remove(elem)
		delete(c.seen, key)
	}
	return false
}

func (c *IdempotencyCache) Mark(key string) {
	if key == "" {
		return
	}
	now := c.clockFn()
	c.mu.Lock()
	defer c.mu.Unlock()
	if elem, ok := c.seen[key]; ok {
		entry := elem.Value.(*cacheEntry)
		entry.exp = now.Add(c.ttl)
		c.order.MoveToBack(elem)
		return
	}
	if len(c.seen) >= c.maxSize {
		for elem := c.order.Front(); elem != nil; {
			next := elem.Next()
			entry := elem.Value.(*cacheEntry)
			if !now.Before(entry.exp) {
				c.order.Remove(elem)
				delete(c.seen, entry.key)
			}
			elem = next
		}
		for len(c.seen) >= c.maxSize && c.order.Len() > 0 {
			oldest := c.order.Front()
			entry := oldest.Value.(*cacheEntry)
			c.order.Remove(oldest)
			delete(c.seen, entry.key)
		}
	}
	elem := c.order.PushBack(&cacheEntry{key: key, exp: now.Add(c.ttl)})
	c.seen[key] = elem
}

// Processor handles individual sync.requested messages with manual-commit semantics.
type Processor struct {
	Runner     BatchRunner
	Producer   Producer
	Cache      *IdempotencyCache
	MaxRetries int
	Logger     *slog.Logger
}

func (p *Processor) publishDLQ(ctx context.Context, rawKey string, rawVal []byte, reason string, attempts int) error {
	sum := sha256.Sum256(rawVal)
	truncated := rawVal
	if len(truncated) > MaxDLQRawPayloadBytes {
		n := MaxDLQRawPayloadBytes
		for n > 0 && MaxDLQRawPayloadBytes-n < utf8.UTFMax && !utf8.RuneStart(rawVal[n]) {
			n--
		}
		truncated = rawVal[:n]
	}
	env := DLQEnvelope{
		EventID:           fmt.Sprintf("dlq-%d", time.Now().UnixNano()),
		OriginalTopic:     TopicSyncRequested,
		OriginalKey:       rawKey,
		Reason:            reason,
		Attempts:          attempts,
		OriginalSizeBytes: len(rawVal),
		SHA256:            hex.EncodeToString(sum[:]),
		RawPayload:        string(truncated),
		OccurredAt:        time.Now().UTC(),
	}
	b, err := json.Marshal(env)
	if err != nil {
		return err
	}
	return p.Producer.Publish(ctx, TopicJobsDLQ, rawKey, b)
}

// ProcessRecord decodes, deduplicates, executes, and publishes results.
// Returning nil means it is SAFE to commit the Kafka offset (either published or routed to DLQ).
// Returning a non-nil error means publishing to Kafka failed, so DO NOT commit the offset!
func (p *Processor) ProcessRecord(ctx context.Context, rawKey string, rawVal []byte) error {
	var req contracts.FetchBatchRequest
	dec := json.NewDecoder(bytes.NewReader(rawVal))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		if p.Logger != nil {
			p.Logger.Warn("poison sync.requested message routed to DLQ", "key", rawKey, "error", err)
		}
		return p.publishDLQ(ctx, rawKey, rawVal, "json_decode_error: "+err.Error(), 1)
	}
	if req.CommandID == "" || req.RunID == "" || len(req.Targets) == 0 {
		return p.publishDLQ(ctx, rawKey, rawVal, "invalid_request: command_id, run_id, and targets required", 1)
	}

	if p.Cache != nil && p.Cache.Has(req.CommandID) {
		if p.Logger != nil {
			p.Logger.Info("skipping duplicate command_id", "command_id", req.CommandID)
		}
		return nil
	}

	maxAttempts := p.MaxRetries + 1
	if maxAttempts < 1 {
		maxAttempts = 1
	}

	var results []contracts.FetchBatchResult
	for attempt := 1; attempt <= maxAttempts; attempt++ {
		results = p.Runner.RunBatch(ctx, req)
		allTransient := len(results) > 0
		for _, r := range results {
			if r.ErrorType != "network_error" && r.ErrorType != "read_error" {
				allTransient = false
				break
			}
		}
		if !allTransient || attempt == maxAttempts || ctx.Err() != nil {
			break
		}
		timer := time.NewTimer(time.Duration(attempt) * 250 * time.Millisecond)
		select {
		case <-timer.C:
			timer.Stop()
		case <-ctx.Done():
			timer.Stop()
			return ctx.Err()
		}
	}

	for _, r := range results {
		if r.Postings == nil {
			r.Postings = []contracts.RawPosting{}
		}
		r.RunID = req.RunID
		r.SchemaVersion = contracts.Version
		payload, err := json.Marshal(r)
		if err != nil {
			return err
		}
		partKey := strings.ToLower(strings.TrimSpace(r.CompanyName))
		if partKey == "" {
			partKey = r.Host
		}
		if err := p.Producer.Publish(ctx, TopicJobsRaw, partKey, payload); err != nil {
			if strings.Contains(err.Error(), "MESSAGE_TOO_LARGE") {
				if p.Logger != nil {
					p.Logger.Warn("oversized jobs.raw result routed to DLQ", "command_id", r.CommandID, "company", r.CompanyName, "bytes", len(payload))
				}
				summary := fmt.Sprintf(`{"command_id":%q,"run_id":%q,"company":%q,"source":%q,"postings":%d,"payload_bytes":%d}`,
					r.CommandID, r.RunID, r.CompanyName, r.SourceName, len(r.Postings), len(payload))
				errMsg := err.Error()
				if len(errMsg) > 512 {
					errMsg = errMsg[:512]
				}
				if dlqErr := p.publishDLQ(ctx, partKey, []byte(summary), "message_too_large: "+errMsg, 1); dlqErr != nil {
					return dlqErr
				}
				// Publish a compact terminal error result so Python's Scatter-Gather barrier completes immediately.
				r = contracts.FetchBatchResult{
					SchemaVersion: contracts.Version,
					CommandID:     r.CommandID,
					RunID:         req.RunID,
					TargetType:    r.TargetType,
					SourceName:    r.SourceName,
					CompanyName:   r.CompanyName,
					Host:          r.Host,
					Status:        contracts.StatusError,
					Postings:      []contracts.RawPosting{},
					RawFetched:    r.RawFetched,
					DurationMS:    r.DurationMS,
					ErrorType:     "message_too_large",
					Error:         fmt.Sprintf("serialized payload (%d bytes) exceeded broker limit: %s", len(payload), errMsg),
				}
				compactPayload, merr := json.Marshal(r)
				if merr != nil {
					return merr
				}
				if pubErr := p.Producer.Publish(ctx, TopicJobsRaw, partKey, compactPayload); pubErr != nil {
					return pubErr
				}
			} else {
				return err // transient/broker error -> do NOT commit offset!
			}
		}
		evt := contracts.FetchHealthEvent{
			SchemaVersion: contracts.Version,
			EventID:       fmt.Sprintf("evt-%s-%d", r.CommandID, time.Now().UnixNano()),
			RunID:         req.RunID,
			CommandID:     r.CommandID,
			Stage:         string(r.TargetType),
			Host:          r.Host,
			Label:         r.CompanyName,
			Status:        contracts.HealthStatus(r.Status),
			Fetched:       r.RawFetched,
			DurationMS:    r.DurationMS,
			Message:       r.Error,
			OccurredAt:    time.Now().UTC(),
		}
		if evt.Status == contracts.HealthStatus(contracts.StatusNotModified) {
			evt.Status = contracts.HealthSkipped
		} else if !evt.Status.IsValid() {
			evt.Status = contracts.HealthCompleted
		}
		eb, err := json.Marshal(evt)
		if err == nil {
			_ = p.Producer.Publish(ctx, TopicFetchEvents, req.RunID, eb)
		}
	}

	if p.Cache != nil {
		p.Cache.Mark(req.CommandID)
	}
	return nil
}

// franzProducer wraps *kgo.Client for synchronous ACK-checked publishes.
type franzProducer struct {
	client *kgo.Client
}

func (f franzProducer) Publish(ctx context.Context, topic, key string, value []byte) error {
	rec := &kgo.Record{
		Topic: topic,
		Key:   []byte(key),
		Value: value,
	}
	return f.client.ProduceSync(ctx, rec).FirstErr()
}

// RunConsumer connects to Redpanda/Kafka with DisableAutoCommit and processes sync.requested until ctx cancels.
func RunConsumer(ctx context.Context, brokers []string, groupID string, d *worker.Dispatcher, logger *slog.Logger) error {
	return RunConsumerWithStatus(ctx, brokers, groupID, d, logger, nil)
}

// RunConsumerWithStatus runs the consumer loop and updates ready for HTTP /readyz probes.
func RunConsumerWithStatus(ctx context.Context, brokers []string, groupID string, d *worker.Dispatcher, logger *slog.Logger, ready *atomic.Bool) error {
	if groupID == "" {
		groupID = "fetcher-go-workers"
	}
	cl, err := kgo.NewClient(
		kgo.SeedBrokers(brokers...),
		kgo.ConsumerGroup(groupID),
		kgo.ConsumeTopics(TopicSyncRequested),
		kgo.DisableAutoCommit(),
		kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()),
		kgo.ProducerBatchCompression(kgo.GzipCompression()),
		kgo.ProducerBatchMaxBytes(10<<20),
	)
	if err != nil {
		return fmt.Errorf("kafkaworker: failed creating client: %w", err)
	}
	defer cl.Close()
	if ready != nil {
		ready.Store(true)
		defer ready.Store(false)
	}

	proc := &Processor{
		Runner:     d,
		Producer:   franzProducer{client: cl},
		Cache:      NewIdempotencyCache(30*time.Minute, 5000),
		MaxRetries: 2,
		Logger:     logger,
	}

	logger.Info("kafka consumer started", "brokers", brokers, "group", groupID, "topic", TopicSyncRequested, "max_workers", 14)
	const maxConcurrentRecords = 14
	for {
		fetches := cl.PollFetches(ctx)
		if ctx.Err() != nil {
			logger.Info("kafka consumer stopping cleanly")
			return nil
		}
		if errs := fetches.Errors(); len(errs) > 0 {
			for _, e := range errs {
				logger.Warn("kafka fetch error", "topic", e.Topic, "partition", e.Partition, "error", e.Err)
			}
		}
		var recs []*kgo.Record
		iter := fetches.RecordIter()
		for !iter.Done() {
			recs = append(recs, iter.Next())
		}
		if len(recs) == 0 {
			continue
		}

		// Execute fetched records concurrently (bounded to 14; limiter enforces per-host + Eightfold jitter).
		outcomes := make([]error, len(recs))
		sem := make(chan struct{}, maxConcurrentRecords)
		var wg sync.WaitGroup
		for i, rec := range recs {
			wg.Add(1)
			go func(idx int, r *kgo.Record) {
				defer wg.Done()
				select {
				case sem <- struct{}{}:
					defer func() { <-sem }()
				case <-ctx.Done():
					outcomes[idx] = ctx.Err()
					return
				}
				outcomes[idx] = proc.ProcessRecord(ctx, string(r.Key), r.Value)
			}(i, rec)
		}
		wg.Wait()

		// Commit only the contiguous error-free prefix per partition so failed offsets are never skipped.
		type partKey struct {
			topic     string
			partition int32
		}
		blocked := make(map[partKey]bool)
		var toCommit []*kgo.Record
		for i, rec := range recs {
			pk := partKey{topic: rec.Topic, partition: rec.Partition}
			if blocked[pk] {
				continue
			}
			if outcomes[i] != nil {
				logger.Error("failed publishing result; withholding offset commit", "topic", rec.Topic, "partition", rec.Partition, "offset", rec.Offset, "error", outcomes[i])
				blocked[pk] = true
				continue
			}
			toCommit = append(toCommit, rec)
		}
		if len(toCommit) > 0 {
			commitCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
			if err := cl.CommitRecords(commitCtx, toCommit...); err != nil {
				logger.Warn("offset commit failed", "count", len(toCommit), "error", err)
			}
			cancel()
		}
		if ctx.Err() != nil {
			logger.Info("kafka consumer stopping cleanly")
			return nil
		}
	}
}
