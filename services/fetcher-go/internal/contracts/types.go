// Package contracts defines the Go wire types matching contracts/v1/*.schema.json.
// Zero database or HTTP dependencies live here — both Python and Go share this exact shape.
package contracts

import "time"

// Version tracks the active contracts/v1 schema version.
const Version = "1.0.0"

// TargetType identifies which kind of fetch work Python asked Go to execute.
// Go has no `enum` keyword, so idiomatic Go uses a named string type + const block.
type TargetType string

const (
	TargetATSBoard         TargetType = "ats_board"
	TargetEnterprisePortal TargetType = "enterprise_portal"
	TargetSitemapJSONLD    TargetType = "sitemap_jsonld"
	TargetEnrichJD         TargetType = "enrich_jd"
	TargetLivenessCheck    TargetType = "liveness_check"
	TargetProbeATS         TargetType = "probe_ats"
)

// IsValid is a value-receiver method on TargetType (Go's alternative to class methods).
func (t TargetType) IsValid() bool {
	switch t {
	case TargetATSBoard,
		TargetEnterprisePortal,
		TargetSitemapJSONLD,
		TargetEnrichJD,
		TargetLivenessCheck,
		TargetProbeATS:
		return true
	default:
		return false
	}
}

// BatchStatus reports the outcome of fetching one target.
type BatchStatus string

const (
	StatusOK          BatchStatus = "ok"
	StatusNotModified BatchStatus = "not_modified"
	StatusCooldown    BatchStatus = "cooldown"
	StatusRateLimited BatchStatus = "rate_limited"
	StatusError       BatchStatus = "error"
)

// IsValid reports whether s is a supported BatchStatus value.
func (s BatchStatus) IsValid() bool {
	switch s {
	case StatusOK, StatusNotModified, StatusCooldown, StatusRateLimited, StatusError:
		return true
	default:
		return false
	}
}

// HealthStatus reports progress state on FetchHealthEvent messages.
type HealthStatus string

const (
	HealthStarted     HealthStatus = "started"
	HealthOK          HealthStatus = "ok"
	HealthSkipped     HealthStatus = "skipped"
	HealthCooldown    HealthStatus = "cooldown"
	HealthRateLimited HealthStatus = "rate_limited"
	HealthError       HealthStatus = "error"
	HealthCompleted   HealthStatus = "completed"
)

// IsValid reports whether h is a supported HealthStatus value.
func (h HealthStatus) IsValid() bool {
	switch h {
	case HealthStarted, HealthOK, HealthSkipped, HealthCooldown, HealthRateLimited, HealthError, HealthCompleted:
		return true
	default:
		return false
	}
}

// RawPosting mirrors backend/app/contracts.py RawPosting.
// Capitalized fields are exported (public) so encoding/json can read/write them.
// Pointers (*string, *time.Time) represent nullable JSON fields (Python's Optional[T] / None).
type RawPosting struct {
	SchemaVersion      string     `json:"schema_version"`
	CommandID          string     `json:"command_id"`
	SourceName         string     `json:"source_name"`
	SubSource          *string    `json:"sub_source,omitempty"`
	ExternalID         string     `json:"external_id"`
	CompanyName        string     `json:"company_name"`
	Title              string     `json:"title"`
	Location           string     `json:"location"`
	WorkMode           string     `json:"work_mode"`
	ApplyURL           string     `json:"apply_url"`
	SourceURL          string     `json:"source_url"`
	SalaryText         string     `json:"salary_text"`
	JDRaw              string     `json:"jd_raw"`
	ATSType            string     `json:"ats_type"`
	DatePosted         *time.Time `json:"date_posted,omitempty"`
	ValidThrough       *time.Time `json:"valid_through,omitempty"`
	PrimaryApplyKind   string     `json:"primary_apply_kind"`
	LocationConfidence string     `json:"location_confidence"`
}

// FetchTarget is the stateless snapshot Python sends Go (zero SQLite access needed).
type FetchTarget struct {
	SchemaVersion        string            `json:"schema_version"`
	CommandID            string            `json:"command_id"`
	TargetType           TargetType        `json:"target_type"`
	SourceName           string            `json:"source_name"`
	CompanyName          string            `json:"company_name"`
	Host                 string            `json:"host"`
	URL                  string            `json:"url"`
	Slug                 string            `json:"slug"`
	Domain               string            `json:"domain"`
	MaxPages             int               `json:"max_pages"`
	ETag                 string            `json:"etag"`
	LastModified         string            `json:"last_modified"`
	KnownURLs            []string          `json:"known_urls"`
	ActiveCooldowns      map[string]string `json:"active_cooldowns"`
	EightfoldJitterMinMS int               `json:"eightfold_jitter_min_ms"`
	EightfoldJitterMaxMS int               `json:"eightfold_jitter_max_ms"`
}

// FetchBatchRequest is the payload sent to POST /v1/fetch-batch (and later sync.requested).
type FetchBatchRequest struct {
	SchemaVersion string        `json:"schema_version"`
	CommandID     string        `json:"command_id"`
	RunID         string        `json:"run_id"`
	Targets       []FetchTarget `json:"targets"`
}

// FetchBatchResult is the per-target result returned to Python's single DB writer.
type FetchBatchResult struct {
	SchemaVersion   string       `json:"schema_version"`
	CommandID       string       `json:"command_id"`
	RunID           string       `json:"run_id"`
	TargetType      TargetType   `json:"target_type"`
	SourceName      string       `json:"source_name"`
	CompanyName     string       `json:"company_name"`
	Host            string       `json:"host"`
	Status          BatchStatus  `json:"status"`
	Postings        []RawPosting `json:"postings"`
	RawFetched      int          `json:"raw_fetched"`
	NewETag         string       `json:"new_etag"`
	NewLastModified string       `json:"new_last_modified"`
	CooldownCode    *int         `json:"cooldown_code,omitempty"`
	CooldownHours   int          `json:"cooldown_hours"`
	DurationMS      int          `json:"duration_ms"`
	ErrorType       string       `json:"error_type"`
	Error           string       `json:"error"`
}

// FetchHealthEvent describes progress emitted during long-running fetch batches.
type FetchHealthEvent struct {
	SchemaVersion string       `json:"schema_version"`
	EventID       string       `json:"event_id"`
	RunID         string       `json:"run_id"`
	CommandID     string       `json:"command_id"`
	Stage         string       `json:"stage"`
	Host          string       `json:"host"`
	Label         string       `json:"label"`
	Status        HealthStatus `json:"status"`
	Fetched       int          `json:"fetched"`
	DurationMS    int          `json:"duration_ms"`
	Message       string       `json:"message"`
	OccurredAt    time.Time    `json:"occurred_at"`
}
