export type AtsType =
  | 'greenhouse'
  | 'lever'
  | 'ashby'
  | 'smartrecruiters'
  | 'workable'
  | 'recruitee'
  | 'workday'
  | 'icims'
  | 'linkedin'
  | 'indeed'
  | 'instahyre'
  | 'naukri'
  | 'wellfound'
  | 'cutshort'
  | 'custom';

export type JobStatus =
  | 'discovered'
  | 'shortlisted'
  | 'tailored'
  | 'referral_requested'
  | 'applied'
  | 'assessment'
  | 'screening'
  | 'interview'
  | 'offer'
  | 'rejected'
  | 'ghosted'
  | 'withdrawn'
  | 'skipped';

export type WorkMode = 'remote' | 'hybrid' | 'onsite' | 'unknown';

export type SkipReason = '' | 'stack' | 'yoe' | 'company' | 'comp' | 'work_mode' | 'location' | 'role' | 'stale' | 'other';

export const JOB_STATUSES: JobStatus[] = [
  'discovered',
  'shortlisted',
  'tailored',
  'referral_requested',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
  'rejected',
  'ghosted',
  'withdrawn',
  'skipped',
];

export const KANBAN_STATUSES: JobStatus[] = [
  'discovered',
  'shortlisted',
  'tailored',
  'referral_requested',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
  'rejected',
];

export const ATS_TYPES: AtsType[] = [
  'greenhouse',
  'lever',
  'ashby',
  'smartrecruiters',
  'workable',
  'recruitee',
  'workday',
  'icims',
  'linkedin',
  'indeed',
  'instahyre',
  'naukri',
  'wellfound',
  'cutshort',
  'custom',
];

export interface Profile {
  id?: number;
  full_name: string;
  email: string;
  phone: string;
  location: string;
  headline: string;
  summary: string;
  linkedin_url: string;
  github_url: string;
  portfolio_url: string;
  other_url: string;
  current_company: string;
  current_title: string;
  years_experience: number | null;
  work_authorization: string;
  requires_sponsorship: boolean;
  notice_period: string;
  willing_to_relocate: boolean;
  preferred_locations: string[];
  target_roles: string[];
  skills: string[];
  blocked_companies: string[];
  work_modes: string[];
  salary_min: number | null;
  salary_currency: string;
  gender: string;
  ethnicity: string;
  veteran_status: string;
  disability_status: string;
  updated_at?: string;
}

export interface ResumeVariant {
  id: number;
  name: string;
  role_focus: string;
  file_name: string | null;
  file_size: number | null;
  has_file: boolean;
  notes: string;
  is_default: boolean;
  created_at: string;
}

export interface AnswerBankItem {
  id: number;
  question: string;
  keywords_csv: string;
  answer: string;
  category: string;
  updated_at: string;
}

export interface Company {
  id: number;
  name: string;
  website: string;
  ats_type: AtsType;
  board_slug: string;
  careers_url: string;
  is_watchlisted: boolean;
  notes: string;
  last_synced_at: string | null;
  last_sync_at?: string | null;
  last_http_status?: number | null;
  last_sync_error?: string;
  last_job_seen_at?: string | null;
  roles_matched_ever?: number;
  board_health?:
    | 'new'
    | 'healthy'
    | 'ok_zero_blr'
    | 'slug_404'
    | 'rate_limited_429'
    | 'blocked_403'
    | 'timeout_error'
    | 'dns_error'
    | 'parse_error'
    | 'empty'
    | 'error'
    | 'cooldown';
  avg_response_days?: number | null;
  funding_stage?: string;
  consecutive_empty_syncs?: number;
  domain_tag?: string;
  sync_cadence?: 'daily' | 'weekly';
  created_at: string;
  job_count: number;
  supports_public_sync: boolean;
}

export interface SyncResult {
  company_id: number;
  company_name: string;
  ats_type: string;
  fetched: number;
  added: number;
  merged: number;
  skipped_duplicates: number;
  filtered_out: number;
  expired: number;
  error: string | null;
}

export interface JobSourceItem {
  id: number;
  job_id: number;
  source_name: string;
  sub_source?: string | null;
  source_url: string;
  external_id: string;
  seen_at: string;
}

export interface AggregatorStatusItem {
  provider: 'serpapi_gjobs' | 'serpapi_workday' | 'jsearch';
  label: string;
  configured: boolean;
  env_keys: string[];
  free_quota_note: string;
  monthly_runs_used: number;
  monthly_free_limit: number | null;
  quota_source?: 'serpapi_account' | 'rapidapi_headers' | 'local_runs_estimate';
  quota_updated_at?: string | null;
  signup_url: string;
  remaining?: number;
  available?: number;
  reserve_buffer?: number;
  reset_at?: string | null;
  days_until_reset?: number;
  daily_allowance?: number;
  next_sync_budget?: number;
  num_pages?: number;
  surplus_mode?: boolean;
  enabled?: boolean;
}

export interface PersonalConfig {
  schema_version: number;
  target_cities: string[];
  target_city_regex: string;
  allow_remote_india: boolean;
  candidate_yoe: number;
  healthcare_badge_enabled: boolean;
  min_yoe: number;
  ideal_max_yoe: number;
  stretch_yoe: number;
  hard_max_min_yoe: number;
  primary_skills: string[];
  allowed_backend_skills: string[];
  blocked_competing_stacks: string[];
  future_track_skills: string[];
  eng_title_keywords: string[];
  include_title_regexes: RegexRuleItem[];
  custom_title_regexes: RegexRuleItem[];
  custom_jd_regexes: RegexRuleItem[];
  disabled_builtin_title_regexes: string[];
  disabled_builtin_jd_regexes: string[];
  target_min_lpa: number;
  fresh_days: number;
  apply_window_ist_start: number;
  apply_window_ist_end: number;
  ai_mismatch_score_cap: number;
  feedback_bound: number;
  min_jd_chars_for_ai: number;
  bad_apply_domains: string[];
  gmail_alert_label: string;
  gmail_lookback_days: number;
  gmail_max_messages: number;
  gmail_sender_rules: string[];
  gmail_indeed_senders: string[];
  jsearch_enabled: boolean;
  jsearch_monthly_limit: number;
  jsearch_reserve_buffer: number;
  jsearch_max_credits_per_sync: number;
  jsearch_date_posted: 'all' | 'today' | '3days' | 'week' | 'month';
  jsearch_exclude_publishers: string[];
  jsearch_queries: string[];
  jsearch_target_company_queries: string[];
  direct_ats_ttl_days: number;
  missed_sync_expire_threshold: number;
  raw_event_ttl_days: number;
}

export interface PersonalConfigResponse {
  config: PersonalConfig;
  defaults: PersonalConfig;
  sections: Record<string, string[]>;
}

export interface SourceFacet {
  key: string;
  label: string;
  group: string;
  count: number;
  low_roi?: boolean;
  warning?: string | null;
}

export interface JobsMetaResponse {
  total_jobs: number;
  source_facets: SourceFacet[];
}

export interface RuntimeConfig {
  hard_max_min_yoe: number;
  default_free_mode: boolean;
  default_max_age_days: number;
  default_ai_verify_limit: number;
  default_hide_ai_mismatch: boolean;
}

export interface ProfileSourceAuditRow {
  area: string;
  source: 'profile_db' | 'config_db' | 'hybrid';
  detail: string;
}

export interface CatalogSummary {
  gcc: number;
  established_product: number;
  service_hint: number;
  healthcare: number;
  team_domain: number;
  profile: number;
  aliases: number;
  auto_learned?: number;
}

export interface GmailOAuthStatus {
  packages_installed: boolean;
  credentials_present: boolean;
  token_present: boolean;
  connected: boolean;
  needs_reauth?: boolean;
  storage_mode?: string;
  email: string;
  label: string;
  lookback_days: number;
  processed_count: number;
  last_sync_at: string | null;
  last_error: string;
  scopes: string[];
  credentials_path: string;
  setup_steps: string[];
}

export interface RegexRuleItem {
  pattern: string;
  label: string;
}

export interface RegexRulesConfig {
  builtin_title_rules: RegexRuleItem[];
  builtin_jd_rules: RegexRuleItem[];
  custom_title_rules: RegexRuleItem[];
  custom_jd_rules: RegexRuleItem[];
  disabled_builtin_title_regexes: string[];
  disabled_builtin_jd_regexes: string[];
}

export interface AppConfigResponse {
  runtime: RuntimeConfig;
  blocklist: {
    user_blocked: string[];
    builtin_blocked: string[];
    builtin_total: number;
    unblocked_overrides: string[];
    builtin_jd_signals: string[];
    custom_service_signals: string[];
  };
  regex_rules?: RegexRulesConfig;
  catalog_summary?: CatalogSummary;
  profile_sources: ProfileSourceAuditRow[];
  quotas: {
    aggregators: AggregatorStatusItem[];
    gemini: { configured: boolean; model: string; setup_url: string; note: string };
  };
  added?: string[];
  reclassification?: { rescored: number; service_or_blocked_jobs: number };
}

export interface DomainCooldownItem {
  domain: string;
  cooldown_until: string;
  last_status_code: number;
  reason: string;
}

export interface SourcingStatus {
  aggregators: AggregatorStatusItem[];
  company_type_counts: Record<string, number>;
  enterprise_portal_count?: number;
  inactive_jobs: number;
  active_cooldowns: DomainCooldownItem[];
}

export interface SavedQueryItem {
  id: number;
  provider: 'serpapi_gjobs' | 'serpapi_workday' | 'jsearch';
  query: string;
  location: string;
  max_age_days: number;
  enabled: boolean;
  last_run_at: string | null;
  created_at: string;
}

export interface QueryRunResult {
  query_id: number;
  provider: string;
  query: string;
  fetched: number;
  added: number;
  merged: number;
  filtered_out: number;
  error: string | null;
}

export interface SyncRunItem {
  id: number;
  source_name: string;
  company_id: number | null;
  company_name: string;
  status: string;
  fetched: number;
  added: number;
  merged: number;
  filtered: number;
  expired: number;
  duration_ms: number;
  error: string;
  rejection_counts_json?: string;
  page_logs_json?: string;
  started_at: string;
}

export interface AiVerdict {
  min_yoe: number | null;
  max_yoe: number | null;
  primary_backend_lang: string;
  role_track: string;
  is_true_match: boolean;
  fit_score: number;
  verdict: string;
  reject_reason: string;
  apply_timing?: 'apply_9am_ist' | 'referral_first' | 'future_go_track' | 'skip' | '';
  verification_basis?: 'full_jd' | 'stub_metadata' | '';
  stack_fit?: number;
  seniority_fit?: number;
  role_depth?: number;
  evidence_quote?: string;
  confidence?: 'high' | 'medium' | 'low' | '';
  prompt_version?: string;
  model: string;
}

export interface MatchDetails {
  matched_skills: string[];
  missing_skills: string[];
  reasons: string[];
  blocked: boolean;
  acceptance_score: number;
  acceptance_reasons: string[];
  min_yoe?: number | null;
  ai_verdict?: AiVerdict | null;
  rule_score?: number | null;
  score_version?: string;
  yoe_gap?: number | null;
  comp_tier?: string;
  embedding_sim?: number | null;
  recommended_resume_id?: number | null;
  recommended_resume_name?: string;
}

export interface ParsedRequirements {
  yoe_min?: number | null;
  yoe_max?: number | null;
  primary_lang?: string;
  skills_required?: string[];
  skills_preferred?: string[];
  education_req?: 'tier1_restricted' | 'btech_cs' | 'not_stated';
  oncall_flag?: 'yes' | 'possible' | 'no';
}

export interface JobEnrichment {
  jd_completeness?: 'full' | 'teaser' | 'short';
  jd_chars?: number;
  freshness_flag?: 'fresh_3d' | 'recent_7d' | 'active_21d' | 'aging_60d' | 'evergreen_60d_plus' | 'undated';
  comp_tier?: string;
  comp_band_lpa?: string;
  comp_source?: 'jd_listed' | 'est_band' | 'none';
  est_25l_plus?: boolean;
  known_stacks?: string[];
  interview_style?: string;
  notice_flag?: 'immediate_30d' | 'standard_60d_ok' | 'not_stated';
  apply_timing?: 'apply_9am_ist' | 'referral_first' | 'future_go_track' | 'skip' | '';
  team_domain?: string;
  healthcare_edge?: boolean;
  healthcare_terms?: string[];
  comp_hint?: string;
  must_have_skills?: string[];
  dealbreakers?: string[];
  best_resume_story?: string;
  parsed_requirements?: ParsedRequirements;
  evergreen_risk?: boolean;
  evergreen_reason?: string;
  referral_search_url?: string;
  enrichment_source?: string;
}

export interface Job {
  id: number;
  company_id: number | null;
  company_name: string;
  title: string;
  location: string;
  work_mode: WorkMode;
  salary_text: string;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string;
  seniority: string;
  canonical_url: string;
  apply_url: string;
  dedup_hash: string;
  source: string;
  sub_source?: string | null;
  ats_type: AtsType;
  external_id: string;
  jd_raw: string;
  jd_len?: number | null;
  status: JobStatus;
  match_score: number;
  match_details: MatchDetails;
  tags_csv: string;
  notes: string;
  date_posted?: string | null;
  valid_through?: string | null;
  last_seen_at?: string | null;
  last_seen_in_feed_at?: string | null;
  missed_sync_count?: number;
  listing_closed?: boolean;
  is_active: boolean;
  company_type: string;
  company_type_reason: string;
  canonical_company?: string;
  skip_reason?: SkipReason;
  primary_apply_kind: string;
  enrichment?: JobEnrichment;
  first_seen_at?: string | null;
  seen_count?: number;
  repost_count?: number;
  closed_at?: string | null;
  follow_up_at: string | null;
  applied_at: string | null;
  discovered_at: string;
  updated_at: string;
}

export interface QAPair {
  question: string;
  answer: string;
}

export interface ApplicationRecord {
  id: number;
  job_id: number;
  resume_variant_id: number | null;
  resume_snapshot_name: string;
  has_resume_snapshot: boolean;
  cover_letter: string;
  submitted_qa: QAPair[];
  confirmation_id: string;
  applied_at: string | null;
  applied_hour_ist?: number | null;
  had_referral?: boolean;
  channel?: string;
  source_snapshot?: string;
  days_to_response?: number | null;
  follow_up_at: string | null;
  notes: string;
  updated_at: string;
}

export interface TimelineEvent {
  id: number;
  job_id: number;
  event_type: string;
  summary: string;
  occurred_at: string;
}

export interface Contact {
  id: number;
  company_id: number | null;
  company_name: string;
  job_id: number | null;
  name: string;
  role: string;
  email: string;
  linkedin_url: string;
  relationship_type: string;
  notes: string;
  last_contacted_at: string | null;
  created_at: string;
}

export interface JobDetail extends Job {
  application: ApplicationRecord | null;
  timeline: TimelineEvent[];
  contacts: Contact[];
  sources: JobSourceItem[];
}

export interface AlertImportResult {
  found_urls: number;
  added: number;
  skipped_duplicates: number;
  items: {
    id: number | null;
    url: string;
    title: string;
    company_name: string;
    ats_type: string;
    status: string;
  }[];
}

export interface TailorPack {
  job_id: number;
  mode: string;
  provider: string;
  tailored_summary: string;
  cover_letter: string;
  highlighted_bullets: string[];
  matched_keywords: string[];
  missing_keywords: string[];
  recommended_resume_id: number | null;
  recommended_resume_name: string;
  warnings: string[];
}

export interface OnDemandSyncResult {
  ats_boards_synced: number;
  enterprise_portals_synced?: number;
  queries_run: number;
  fetched: number;
  added: number;
  merged: number;
  filtered_out: number;
  enriched_count?: number;
  deleted_total: number;
  deleted_inactive: number;
  deleted_expired: number;
  deleted_old: number;
  ai_verified?: number;
  ai_flagged_mismatch?: number;
  sample_deleted: string[];
  errors: string[];
}

export interface SyncStepLog {
  stage: string;
  index: number;
  total: number;
  label: string;
  status: 'running' | 'ok' | 'error' | 'cooldown' | 'skipped';
  fetched: number;
  added: number;
  merged: number;
  filtered_out: number;
  expired: number;
  duration_ms: number;
  error?: string | null;
  note?: string;
  detail?: string;
}

export interface SyncStreamEvent {
  type: 'plan' | 'phase' | 'step_start' | 'step_done' | 'complete';
  stage?: string;
  index?: number;
  total?: number;
  total_steps?: number;
  label?: string;
  detail?: string;
  status?: 'ok' | 'error' | 'cooldown' | 'skipped';
  fetched?: number;
  added?: number;
  merged?: number;
  filtered_out?: number;
  expired?: number;
  duration_ms?: number;
  error?: string | null;
  note?: string;
  ai_model?: string;
  summary?: OnDemandSyncResult;
}

export interface PruneResult {
  max_age_days: number;
  deleted_total: number;
  deleted_inactive: number;
  deleted_expired: number;
  deleted_old: number;
  sample_deleted: string[];
}

export type TaskKind =
  | ''
  | 'on_demand_sync'
  | 'verify_ai'
  | 'enrich_thin'
  | 'prune'
  | 'sync_all'
  | 'run_queries'
  | 'reclassify'
  | 'purge_mismatches'
  | 'gmail_sync'
  | 'resolve_alerts';

export interface BulkApplyRequest {
  job_ids: number[];
  resume_id?: number | null;
  follow_up_date?: string | null;
  notes?: string;
}

export interface BulkApplyResponse {
  updated: number;
  failed: number[];
  skipped?: number[];
}

export interface VerifyAiSummary {
  verified?: number;
  flagged_mismatch?: number;
  remaining_unverified?: number;
  errors?: string[];
  error_count?: number;
}

export interface ReclassifySummary {
  reclassified?: number;
}

export interface PurgeMismatchesSummary {
  deleted_mismatches?: number;
  kept_go_roles?: number;
}

export interface GmailSyncSummary {
  emails_checked?: number;
  added?: number;
  merged?: number;
  error?: string | null;
  resolved?: ResolveAlertsSummary;
}

export interface ResolveAlertsSummary {
  checked_alerts?: number;
  upgraded_jobs_count?: number;
  auto_added_boards?: string[];
  skipped_service?: number;
}

export type TaskSummary =
  | OnDemandSyncResult
  | PruneResult
  | VerifyAiSummary
  | ReclassifySummary
  | PurgeMismatchesSummary
  | GmailSyncSummary
  | ResolveAlertsSummary
  | Record<string, unknown>;

export interface BackendTaskStatus {
  task_id: string | null;
  kind: TaskKind;
  title: string;
  status: 'idle' | 'running' | 'completed' | 'cancelled' | 'failed';
  phase: string;
  done: number;
  total: number;
  current_label: string;
  logs: SyncStepLog[];
  kafka_run_id?: string | null;
  kafka_expected?: number;
  kafka_stats?: {
    boards: number;
    fetched: number;
    added: number;
    merged: number;
    filtered_out: number;
    errors: number;
  };
  summary: TaskSummary | null;
  error: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms?: number;
  cancel_requested: boolean;
}

export interface AiStatus {
  configured: boolean;
  provider: string;
  model: string;
  ollama_base_url: string;
}

export interface DueFollowUpItem extends Job {
  is_overdue?: boolean;
}

export interface FunnelCounts {
  discovered: number;
  shortlisted: number;
  applied: number;
  callback: number;
  interview: number;
  offer: number;
}

export interface SourceScorecardEntry {
  runs: number;
  fetched: number;
  added: number;
  historical_added?: number;
  merged: number;
  filtered: number;
  errors: number;
  active_jobs?: number;
  inactive_jobs?: number;
  historical_jobs?: number;
  ai_verified: number;
  ai_match: number;
  applied: number;
  responded: number;
  rejected?: number;
  added_per_1k_fetched: number;
  error_rate_pct: number;
  ai_true_match_rate_pct: number | null;
  avg_freshness_days: number | null;
  callback_rate_pct: number | null;
  rejection_rate_pct?: number | null;
  low_roi?: boolean;
  roi_tier?: string;
  warning?: string | boolean | null;
  note?: string | null;
}

export interface ResumeAbSummary {
  assigned_variant_count: number;
  assigned_applied: number;
  unassigned_applied: number;
  has_comparable_variants: boolean;
  min_sample_met: boolean;
  note: string;
}

export interface ReferralFunnel {
  asked_total: number;
  still_waiting: number;
  overdue_followups: number;
  got_referral_applied: number;
  no_reply_direct_applied: number;
}

export interface AnalyticsData {
  total_jobs: number;
  inactive_jobs?: number;
  referral_requested?: number;
  referral_funnel?: ReferralFunnel;
  applied_count: number;
  applied_7d?: number;
  active_interviews?: number;
  responded_count: number;
  callback_count?: number;
  rejected_count?: number;
  interview_count: number;
  offer_count: number;
  response_rate: number;
  callback_rate?: number;
  rejection_rate?: number;
  avg_match_score: number;
  avg_match_score_recommended?: number;
  recommended_count?: number;
  funnel?: FunnelCounts;
  by_status: Record<string, number>;
  by_ats: Record<string, number>;
  by_source: Record<string, number>;
  by_work_mode: Record<string, number>;
  due_follow_ups: Job[];
  due_follow_ups_items?: DueFollowUpItem[];
  due_follow_ups_total?: number;
  overdue_follow_ups_count?: number;
  upcoming_follow_ups_count?: number;
  data_health?: {
    total: number;
    full_jd_count: number;
    teaser_jd_count?: number;
    short_jd_count?: number;
    enriched_count: number;
    ai_verified_count?: number;
    work_mode_known_count: number;
    evergreen_60d_count: number;
    undated_count: number;
  };
  outcome_insights?: {
    by_resume_variant: Record<string, { applied: number; responded: number; rejected?: number }>;
    unassigned_resume_applications?: { applied: number; responded: number; rejected?: number };
    resume_ab_summary?: ResumeAbSummary;
    by_apply_window: Record<string, { applied: number; responded: number; rejected?: number }>;
    by_referral: Record<string, { applied: number; responded: number; rejected?: number }>;
  };
  source_scorecard?: Record<string, SourceScorecardEntry>;
}

export interface EmbeddingsStatus {
  configured: boolean;
  model: string;
  cached_jobs: number;
  cached_resumes: number;
  eligible_jobs: number;
  missing_jobs: number;
  total_resumes: number;
  note: string;
}

export interface RerankerStatus {
  ready: boolean;
  decision_count: number;
  required_decisions: number;
  outcome_count: number;
  required_outcomes: number;
  structured_skip_count: number;
  positive_count: number;
  negative_count: number;
  active_model_saved: boolean;
  saved_metrics?: Record<string, unknown> | null;
  note: string;
}

export interface NearDuplicateClusters {
  cluster_count: number;
  duplicate_count: number;
  clusters: {
    representative_id: number;
    company: string;
    duplicate_ids: number[];
    titles: string[];
  }[];
}

export interface RescoreAllResult {
  rescored: number;
  avg_match_before: number;
  avg_match_after: number;
  avg_acc_before: number;
  avg_acc_after: number;
  score_version: string;
}
