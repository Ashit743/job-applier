package contracts

import (
	"bytes"
	"encoding/json"
	"testing"
	"time"
)

// decodeStrict unmarshals JSON while rejecting any unknown field names.
// This catches Python<->Go typo drift immediately (e.g. applyUrl vs apply_url).
func decodeStrict(raw []byte, dst any) error {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	return dec.Decode(dst)
}

func TestFetchBatchRequestStrictDecodeAndRoundTrip(t *testing.T) {
	raw := []byte(`{
		"schema_version": "1.0.0",
		"command_id": "cmd-1",
		"run_id": "run-1",
		"targets": [{
			"schema_version": "1.0.0",
			"command_id": "cmd-t1",
			"target_type": "sitemap_jsonld",
			"source_name": "sitemap_jsonld",
			"company_name": "Optum",
			"host": "careers.unitedhealthgroup.com",
			"url": "https://careers.unitedhealthgroup.com/sitemap.xml",
			"slug": "",
			"domain": "",
			"max_pages": 16,
			"etag": "\"v1-etag\"",
			"last_modified": "Sat, 26 Dec 2026 00:00:00 GMT",
			"known_urls": ["https://careers.unitedhealthgroup.com/job/1"],
			"active_cooldowns": {"paypal.eightfold.ai": "2026-12-27T10:00:00Z"},
			"eightfold_jitter_min_ms": 2500,
			"eightfold_jitter_max_ms": 4500
		}]
	}`)

	var req FetchBatchRequest
	if err := decodeStrict(raw, &req); err != nil {
		t.Fatalf("decodeStrict failed: %v", err)
	}
	if req.SchemaVersion != Version || len(req.Targets) != 1 {
		t.Fatalf("unexpected request header: version=%q len=%d", req.SchemaVersion, len(req.Targets))
	}
	tgt := req.Targets[0]
	if !tgt.TargetType.IsValid() {
		t.Errorf("expected valid target_type, got %q", tgt.TargetType)
	}
	if tgt.ETag != `"v1-etag"` || len(tgt.KnownURLs) != 1 {
		t.Errorf("snapshot fields did not round-trip: etag=%q known=%v", tgt.ETag, tgt.KnownURLs)
	}

	encoded, err := json.Marshal(req)
	if err != nil {
		t.Fatalf("json.Marshal failed: %v", err)
	}
	var again FetchBatchRequest
	if err := decodeStrict(encoded, &again); err != nil {
		t.Fatalf("re-decode failed: %v", err)
	}
	if again.Targets[0].ActiveCooldowns["paypal.eightfold.ai"] != "2026-12-27T10:00:00Z" {
		t.Errorf("cooldown map lost during round-trip: %+v", again.Targets[0].ActiveCooldowns)
	}
}

func TestFetchBatchResultNullableFields(t *testing.T) {
	code429 := 429
	posted := time.Date(2026, 12, 27, 2, 30, 0, 0, time.UTC)
	sub := "linkedin"

	res := FetchBatchResult{
		SchemaVersion: Version,
		CommandID:     "cmd-t1",
		RunID:         "run-1",
		TargetType:    TargetATSBoard,
		SourceName:    "greenhouse",
		CompanyName:   "Acme",
		Host:          "boards-api.greenhouse.io",
		Status:        StatusRateLimited,
		CooldownCode:  &code429,
		CooldownHours: 6,
		Postings: []RawPosting{
			{
				SchemaVersion: Version,
				CommandID:     "cmd-t1",
				SourceName:    "greenhouse",
				SubSource:     &sub,
				CompanyName:   "Acme",
				Title:         "Backend Engineer",
				ApplyURL:      "https://boards.greenhouse.io/acme/jobs/1",
				DatePosted:    &posted,
				ValidThrough:  nil, // explicitly null / omitted
			},
		},
	}

	data, err := json.Marshal(res)
	if err != nil {
		t.Fatalf("Marshal failed: %v", err)
	}
	var decoded FetchBatchResult
	if err := decodeStrict(data, &decoded); err != nil {
		t.Fatalf("decodeStrict failed: %v", err)
	}
	if decoded.CooldownCode == nil || *decoded.CooldownCode != 429 {
		t.Fatalf("expected CooldownCode=429, got %v", decoded.CooldownCode)
	}
	if decoded.Postings[0].DatePosted == nil || !decoded.Postings[0].DatePosted.Equal(posted) {
		t.Fatalf("DatePosted mismatch: got %v want %v", decoded.Postings[0].DatePosted, posted)
	}
	if decoded.Postings[0].ValidThrough != nil {
		t.Errorf("expected nil ValidThrough, got %v", decoded.Postings[0].ValidThrough)
	}
}

func TestUnknownFieldRejected(t *testing.T) {
	bad := []byte(`{"schema_version":"1.0.0","command_id":"c1","run_id":"r1","typo_field":true}`)
	var req FetchBatchRequest
	if err := decodeStrict(bad, &req); err == nil {
		t.Fatal("expected error for unknown JSON field, got nil")
	}
}

// TestEnumValidation demonstrates Go's table-driven test idiom.
func TestEnumValidation(t *testing.T) {
	cases := []struct {
		name string
		got  bool
		want bool
	}{
		{"valid target ats", TargetATSBoard.IsValid(), true},
		{"valid target sitemap", TargetSitemapJSONLD.IsValid(), true},
		{"invalid target", TargetType("scrape_linkedin").IsValid(), false},
		{"valid status not_modified", StatusNotModified.IsValid(), true},
		{"invalid status", BatchStatus("maybe").IsValid(), false},
		{"valid health completed", HealthCompleted.IsValid(), true},
		{"invalid health", HealthStatus("unknown").IsValid(), false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if tc.got != tc.want {
				t.Errorf("got %v, want %v", tc.got, tc.want)
			}
		})
	}
}
