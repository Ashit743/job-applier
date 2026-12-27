import type {
  AiStatus,
  AlertImportResult,
  AnalyticsData,
  AnswerBankItem,
  AppConfigResponse,
  ApplicationRecord,
  RuntimeConfig,
  BackendTaskStatus,
  Company,
  Contact,
  EmbeddingsStatus,
  GmailOAuthStatus,
  Job,
  JobDetail,
  JobsMetaResponse,
  JobStatus,
  NearDuplicateClusters,
  PersonalConfig,
  PersonalConfigResponse,
  Profile,
  PruneResult,
  QAPair,
  QueryRunResult,
  RerankerStatus,
  RescoreAllResult,
  ResumeVariant,
  SavedQueryItem,
  SourcingStatus,
  SyncResult,
  SyncRunItem,
  TailorPack,
  TimelineEvent,
} from './types';

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore non-json error bodies
    }
    throw new ApiError(msg, res.status);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; version: string }>('/api/health'),
  seedDemo: () => request<{ added_companies: number; added_jobs: number }>('/api/seed-demo', { method: 'POST' }),
  aiStatus: () => request<AiStatus>('/api/ai/status'),
  pruneStaleJobs: (max_age_days = 21) =>
    request<PruneResult>(`/api/sourcing/prune?max_age_days=${max_age_days}`, { method: 'POST' }),
  importAlert: (raw_content: string, default_status: JobStatus = 'discovered') =>
    request<AlertImportResult>('/api/jobs/import-alert', {
      method: 'POST',
      body: JSON.stringify({ raw_content, default_status }),
    }),
  tailorJob: (jobId: number) => request<TailorPack>(`/api/jobs/${jobId}/tailor`, { method: 'POST' }),

  // Analytics
  getAnalytics: () => request<AnalyticsData>('/api/analytics'),
  getRerankerStatus: () => request<RerankerStatus>('/api/analytics/reranker'),
  getFeedbackDiagnostics: () => request<Record<string, unknown>>('/api/analytics/feedback-diagnostics'),

  // Jobs
  getJobsMeta: () => request<JobsMetaResponse>('/api/jobs/meta'),
  listJobs: (params?: { q?: string; status?: string; ats_type?: string; sources?: string[]; work_mode?: string; sort?: string; include_jd?: boolean }) => {
    const sp = new URLSearchParams();
    if (params?.q) sp.set('q', params.q);
    if (params?.status) sp.set('status', params.status);
    if (params?.ats_type) sp.set('ats_type', params.ats_type);
    if (params?.sources && params.sources.length > 0) {
      for (const s of params.sources) {
        if (s.trim()) sp.append('sources', s.trim());
      }
    }
    if (params?.work_mode) sp.set('work_mode', params.work_mode);
    if (params?.sort) sp.set('sort', params.sort);
    if (params?.include_jd === false) sp.set('include_jd', 'false');
    const qs = sp.toString();
    return request<Job[]>(`/api/jobs${qs ? `?${qs}` : ''}`);
  },
  getJob: (id: number) => request<JobDetail>(`/api/jobs/${id}`),
  enrichJob: (id: number) =>
    request<{ enriched: boolean; reason: string; source: string; jd_len: number; job: Job }>(
      `/api/jobs/${id}/enrich`,
      { method: 'POST' },
    ),
  detectAts: (url: string) =>
    request<{ canonical_url: string; ats_type: string }>(`/api/jobs/detect-ats?url=${encodeURIComponent(url)}`, {
      method: 'POST',
    }),
  createJob: (payload: Record<string, unknown>) =>
    request<Job>('/api/jobs', { method: 'POST', body: JSON.stringify(payload) }),
  updateJob: (id: number, payload: Partial<Job> & { url?: string }) =>
    request<Job>(`/api/jobs/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  bulkStatus: (job_ids: number[], status: JobStatus) =>
    request<{ updated: number }>('/api/jobs/bulk-status', {
      method: 'POST',
      body: JSON.stringify({ job_ids, status }),
    }),
  deleteJob: (id: number) => request<void>(`/api/jobs/${id}`, { method: 'DELETE' }),
  rescoreAllJobs: () => request<RescoreAllResult>('/api/jobs/rescore-all', { method: 'POST' }),
  getEmbeddingsStatus: () => request<EmbeddingsStatus>('/api/jobs/embeddings/status'),
  computeEmbeddings: (limit = 50) =>
    request<{ computed_resumes: number; computed_jobs: number; skipped_cached: number; errors: string[] }>(
      `/api/jobs/embeddings/compute?limit=${limit}`,
      { method: 'POST' },
    ),
  getNearDuplicates: () => request<NearDuplicateClusters>('/api/jobs/near-duplicates'),
  getJobResumeMatch: (jobId: number) =>
    request<{
      job_id: number;
      cached: boolean;
      best_resume_id: number | null;
      best_resume_name: string;
      similarity: number | null;
      embedding_bonus: number;
      all_resumes: Record<string, unknown>[];
    }>(`/api/jobs/${jobId}/resume-match`),
  recheckLiveness: (limit = 30, minAgeDays = 14) =>
    request<{
      eligible: number;
      checked: number;
      still_live: number;
      marked_closed: number;
      deactivated: number;
      skipped_cooldown: number;
      errors: string[];
    }>(`/api/jobs/recheck-liveness?limit=${limit}&min_age_days=${minAgeDays}`, { method: 'POST' }),
  addTimelineEvent: (jobId: number, event_type: string, summary: string) =>
    request<TimelineEvent>(`/api/jobs/${jobId}/events`, {
      method: 'POST',
      body: JSON.stringify({ event_type, summary }),
    }),
  deleteTimelineEvent: (jobId: number, eventId: number) =>
    request<void>(`/api/jobs/${jobId}/events/${eventId}`, { method: 'DELETE' }),
  saveApplication: (
    jobId: number,
    payload: {
      resume_variant_id: number | null;
      cover_letter: string;
      submitted_qa: QAPair[];
      confirmation_id: string;
      applied_at?: string | null;
      applied_hour_ist?: number | null;
      had_referral?: boolean;
      follow_up_at?: string | null;
      notes: string;
      mark_applied: boolean;
    },
  ) =>
    request<ApplicationRecord>(`/api/jobs/${jobId}/application`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  // Companies
  listCompanies: () => request<Company[]>('/api/companies'),
  createCompany: (payload: Partial<Company>) =>
    request<Company>('/api/companies', { method: 'POST', body: JSON.stringify(payload) }),
  updateCompany: (id: number, payload: Partial<Company>) =>
    request<Company>(`/api/companies/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteCompany: (id: number) => request<void>(`/api/companies/${id}`, { method: 'DELETE' }),
  syncCompany: (id: number, filterByProfile = true, locationFilter = '') => {
    const sp = new URLSearchParams({ filter_by_profile: String(filterByProfile) });
    if (locationFilter.trim()) sp.set('location_filter', locationFilter.trim());
    return request<SyncResult>(`/api/companies/${id}/sync?${sp.toString()}`, { method: 'POST' });
  },
  syncAllCompanies: (filterByProfile = true, locationFilter = '') => {
    const sp = new URLSearchParams({ filter_by_profile: String(filterByProfile) });
    if (locationFilter.trim()) sp.set('location_filter', locationFilter.trim());
    return request<SyncResult[]>(`/api/companies/sync-all?${sp.toString()}`, { method: 'POST' });
  },
  discoverCompanyAts: (id: number) =>
    request<{ detected: boolean; ats_type: string; board_slug: string; message: string }>(
      `/api/companies/${id}/discover-ats`,
      { method: 'POST' },
    ),
  crawlCompanyJsonld: (id: number) =>
    request<SyncResult>(`/api/companies/${id}/crawl-jsonld`, { method: 'POST' }),
  bulkImportCompanies: (csv_text: string, auto_detect_ats = false) =>
    request<{ added: number; skipped_duplicates: number; ats_detected: number }>(
      '/api/sourcing/companies/bulk-import',
      { method: 'POST', body: JSON.stringify({ csv_text, auto_detect_ats }) },
    ),

  // Sourcing v2: Aggregators, Saved Queries, Sync Health & Cooldowns
  getSourcingStatus: () => request<SourcingStatus>('/api/sourcing/status'),
  clearCooldown: (domain: string) =>
    request<void>(`/api/sourcing/cooldowns/${encodeURIComponent(domain)}`, { method: 'DELETE' }),
  listSyncRuns: (limit = 40, offset = 0) =>
    request<SyncRunItem[]>(`/api/sourcing/sync-runs?limit=${limit}&offset=${offset}`),
  listSavedQueries: () => request<SavedQueryItem[]>('/api/sourcing/queries'),
  createSavedQuery: (payload: {
    provider: 'serpapi_gjobs' | 'serpapi_workday' | 'jsearch';
    query: string;
    location: string;
    max_age_days: number;
  }) => request<SavedQueryItem>('/api/sourcing/queries', { method: 'POST', body: JSON.stringify(payload) }),
  deleteSavedQuery: (id: number) => request<void>(`/api/sourcing/queries/${id}`, { method: 'DELETE' }),
  runSavedQueries: (queryId?: number) =>
    request<QueryRunResult[]>(`/api/sourcing/queries/run${queryId ? `?query_id=${queryId}` : ''}`, {
      method: 'POST',
    }),
  reclassifyJobs: () => request<{ reclassified: number }>('/api/sourcing/reclassify', { method: 'POST' }),
  getGeminiStatus: () =>
    request<{
      configured: boolean;
      model: string;
      setup_url: string;
      note: string;
      unverified_eligible_count?: number;
      unverified_stub_count?: number;
      verified_count?: number;
      stub_verified_count?: number;
      short_skipped_count?: number;
      rpm_cap?: number;
      pacing_secs?: number;
      est_minutes_remaining?: number;
    }>('/api/gemini/status'),
  getGeminiTaskStatus: () => request<BackendTaskStatus>('/api/gemini/task/status'),
  startGeminiTask: (limit = 0) =>
    request<BackendTaskStatus>(`/api/gemini/task/start?limit=${limit}`, { method: 'POST' }),
  cancelGeminiTask: () => request<BackendTaskStatus>('/api/gemini/task/cancel', { method: 'POST' }),
  clearGeminiTaskLogs: () => request<BackendTaskStatus>('/api/gemini/task/clear', { method: 'POST' }),
  verifyJobAi: (jobId: number) =>
    request<{ job_id: number; match_score: number; verdict: Record<string, unknown> }>(
      `/api/jobs/${jobId}/verify-ai`,
      { method: 'POST' },
    ),
  verifyBatchAi: (limit = 10) =>
    request<{ verified: number; flagged_mismatch: number; errors: string[] }>(
      `/api/sourcing/verify-ai?limit=${limit}`,
      { method: 'POST' },
    ),
  enrichThinJds: (limit = 25, max_jd_chars = 1000) =>
    request<{
      checked: number;
      remaining_thin: number;
      enriched: number;
      marked_dead: number;
      skipped_cooldown: number;
      errors: string[];
    }>(`/api/sourcing/enrich-thin?limit=${limit}&max_jd_chars=${max_jd_chars}`, { method: 'POST' }),
  enableHighRoiPreset: () =>
    request<{ enabled_xray: number; disabled_broad: number }>('/api/sourcing/queries/preset-high-roi', { method: 'POST' }),
  purgeAiMismatches: () =>
    request<{ deleted_mismatches: number }>('/api/sourcing/purge-ai-mismatches', { method: 'POST' }),
  exportBackupJson: () => request<Record<string, unknown>>('/api/sourcing/backup'),

  // Configuration & DB-backed blocklist
  getConfig: () => request<AppConfigResponse>('/api/config'),
  updateConfig: (payload: Partial<RuntimeConfig> & { custom_service_signals?: string[] }) =>
    request<AppConfigResponse>('/api/config', { method: 'PUT', body: JSON.stringify(payload) }),
  getPersonalConfig: () => request<PersonalConfigResponse>('/api/config/personal'),
  updatePersonalConfig: (payload: PersonalConfig, rescore = false) =>
    request<{ config: PersonalConfig; reclassification?: { rescored: number; service_or_blocked_jobs: number } }>(
      `/api/config/personal?rescore=${String(rescore)}`,
      { method: 'PUT', body: JSON.stringify(payload) },
    ),
  resetPersonalConfig: (section?: string, rescore = false) => {
    const sp = new URLSearchParams({ rescore: String(rescore) });
    if (section) sp.set('section', section);
    return request<{ config: PersonalConfig; section: string; reclassification?: { rescored: number; service_or_blocked_jobs: number } }>(
      `/api/config/personal/reset?${sp.toString()}`,
      { method: 'POST' },
    );
  },
  addBlockedCompanies: (companies: string[]) =>
    request<AppConfigResponse>('/api/config/blocked-companies', {
      method: 'POST',
      body: JSON.stringify({ companies }),
    }),
  removeBlockedCompany: (name: string, allowBuiltin = false) =>
    request<AppConfigResponse>(
      `/api/config/blocked-companies/${encodeURIComponent(name)}?allow_builtin=${String(allowBuiltin)}`,
      { method: 'DELETE' },
    ),
  unblockBuiltin: (name: string) =>
    request<AppConfigResponse>('/api/config/unblock-builtin', {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  restoreBuiltin: (name: string) =>
    request<AppConfigResponse>(`/api/config/unblock-builtin/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),
  probeJsearchQuota: () =>
    request<{ fetched: number; quota: { used: number; limit: number; remaining: number; updated_at: string } | null }>(
      '/api/config/jsearch-probe',
      { method: 'POST' },
    ),
  addRegexRule: (scope: 'title' | 'jd', pattern: string, label: string) =>
    request<AppConfigResponse>('/api/config/regex-rules', {
      method: 'POST',
      body: JSON.stringify({ scope, pattern, label }),
    }),
  deleteRegexRule: (scope: 'title' | 'jd', pattern: string) =>
    request<AppConfigResponse>(
      `/api/config/regex-rules?scope=${encodeURIComponent(scope)}&pattern=${encodeURIComponent(pattern)}`,
      { method: 'DELETE' },
    ),
  toggleBuiltinRegexRule: (scope: 'title' | 'jd', pattern: string, enabled: boolean) =>
    request<AppConfigResponse>('/api/config/regex-rules/toggle-builtin', {
      method: 'POST',
      body: JSON.stringify({ scope, pattern, enabled }),
    }),
  testRegexRule: (title: string, jd_raw: string) =>
    request<{ title_matched: boolean; title_reason: string; jd_matched: boolean; jd_reason: string }>(
      '/api/config/regex-rules/test',
      { method: 'POST', body: JSON.stringify({ title, jd_raw }) },
    ),
  getGmailStatus: () => request<GmailOAuthStatus>('/api/config/gmail/status'),
  updateGmailSettings: (payload: { label?: string; lookback_days?: number }) =>
    request<GmailOAuthStatus>('/api/config/gmail/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  connectGmailOAuth: () =>
    request<{ started: boolean; message: string }>('/api/config/gmail/connect', { method: 'POST' }),
  disconnectGmailOAuth: () =>
    request<GmailOAuthStatus>('/api/config/gmail/disconnect', { method: 'POST' }),
  startGmailSyncTask: () =>
    request<BackendTaskStatus>('/api/sourcing/task/start/gmail-sync', { method: 'POST' }),
  backfillIndeedEmails: (days = 30) =>
    request<{ days: number; emails_checked: number; fetched: number; added: number; merged: number; filtered_out: number; error: string | null }>(
      `/api/sourcing/gmail/backfill-indeed?days=${days}`,
      { method: 'POST' },
    ),
  startResolveAlertsTask: (max_jobs = 20, max_new_probes = 12) =>
    request<BackendTaskStatus>(
      `/api/sourcing/task/start/resolve-alerts?max_jobs=${max_jobs}&max_new_probes=${max_new_probes}`,
      { method: 'POST' },
    ),

  // Server-side single-flight background task API (survives F5 & tab switches)
  getTaskStatus: () => request<BackendTaskStatus>('/api/sourcing/task/status'),
  cancelTask: () => request<BackendTaskStatus>('/api/sourcing/task/cancel', { method: 'POST' }),
  clearTaskLogs: () => request<BackendTaskStatus>('/api/sourcing/task/clear', { method: 'POST' }),
  startOnDemandSyncTask: (payload: {
    include_ats: boolean;
    include_weekly_boards?: boolean;
    include_enterprise: boolean;
    include_enrich: boolean;
    include_queries: boolean;
    include_gmail: boolean;
    include_ai_verify: boolean;
    ai_verify_limit: number;
    filter_by_profile: boolean;
    prune_stale: boolean;
    max_age_days: number;
  }) =>
    request<BackendTaskStatus>('/api/sourcing/task/start/on-demand-sync', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  startEnrichThinTask: (limit = 25, max_jd_chars = 1000) =>
    request<BackendTaskStatus>(
      `/api/sourcing/task/start/enrich-thin?limit=${limit}&max_jd_chars=${max_jd_chars}`,
      { method: 'POST' },
    ),
  startPruneTask: (max_age_days = 21) =>
    request<BackendTaskStatus>(`/api/sourcing/task/start/prune?max_age_days=${max_age_days}`, { method: 'POST' }),
  startSyncAllTask: (filter_by_profile = true) =>
    request<BackendTaskStatus>(`/api/sourcing/task/start/sync-all?filter_by_profile=${filter_by_profile}`, {
      method: 'POST',
    }),
  startRunQueriesTask: (queryId?: number) =>
    request<BackendTaskStatus>(
      `/api/sourcing/task/start/run-queries${queryId ? `?query_id=${queryId}` : ''}`,
      { method: 'POST' },
    ),
  startReclassifyTask: () => request<BackendTaskStatus>('/api/sourcing/task/start/reclassify', { method: 'POST' }),
  startPurgeMismatchesTask: () =>
    request<BackendTaskStatus>('/api/sourcing/task/start/purge-mismatches', { method: 'POST' }),
  geminiSearchJobs: (query: string, location = 'Bengaluru, India') =>
    request<{
      grounding_links_found: number;
      official_job_links_kept: number;
      added: number;
      merged: number;
      filtered_out: number;
      model: string;
    }>(
      `/api/sourcing/gemini-search?query=${encodeURIComponent(query)}&location=${encodeURIComponent(location)}`,
      { method: 'POST' },
    ),

  // Vault: Profile, Resumes, Answers
  getProfile: () => request<Profile>('/api/profile'),
  updateProfile: (payload: Profile) =>
    request<Profile>('/api/profile', { method: 'PUT', body: JSON.stringify(payload) }),
  listResumes: () => request<ResumeVariant[]>('/api/resumes'),
  createResume: (payload: { name: string; role_focus: string; notes: string; is_default: boolean }) =>
    request<ResumeVariant>('/api/resumes', { method: 'POST', body: JSON.stringify(payload) }),
  updateResume: (id: number, payload: Partial<ResumeVariant>) =>
    request<ResumeVariant>(`/api/resumes/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  uploadResumeFile: (id: number, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return request<ResumeVariant>(`/api/resumes/${id}/upload`, { method: 'POST', body: fd });
  },
  deleteResume: (id: number) => request<void>(`/api/resumes/${id}`, { method: 'DELETE' }),

  listAnswers: () => request<AnswerBankItem[]>('/api/answers'),
  createAnswer: (payload: { question: string; keywords_csv: string; answer: string; category: string }) =>
    request<AnswerBankItem>('/api/answers', { method: 'POST', body: JSON.stringify(payload) }),
  updateAnswer: (id: number, payload: Partial<AnswerBankItem>) =>
    request<AnswerBankItem>(`/api/answers/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteAnswer: (id: number) => request<void>(`/api/answers/${id}`, { method: 'DELETE' }),

  // Contacts
  listContacts: () => request<Contact[]>('/api/contacts'),
  createContact: (payload: Partial<Contact>) =>
    request<Contact>('/api/contacts', { method: 'POST', body: JSON.stringify(payload) }),
  updateContact: (id: number, payload: Partial<Contact>) =>
    request<Contact>(`/api/contacts/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteContact: (id: number) => request<void>(`/api/contacts/${id}`, { method: 'DELETE' }),
};
