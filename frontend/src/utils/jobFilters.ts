import type { Job, JobStatus } from '../types';

export type QuickFilter =
  | 'recommended'
  | 'top'
  | 'direct_ats'
  | 'stretch'
  | 'go'
  | 'pipeline'
  | 'needs_jd'
  | 'all';

export const QUICK_FILTERS: readonly QuickFilter[] = [
  'recommended',
  'top',
  'direct_ats',
  'stretch',
  'go',
  'pipeline',
  'needs_jd',
  'all',
];

export const CLOSED_OUTCOME_STATUSES: ReadonlySet<JobStatus> = new Set([
  'skipped',
  'rejected',
  'withdrawn',
  'ghosted',
]);

export const REJECTED_CLOSED_STATUSES: ReadonlySet<JobStatus> = new Set([
  'rejected',
  'withdrawn',
  'ghosted',
]);

export const APPLIED_OR_BEYOND_STATUSES: ReadonlySet<JobStatus> = new Set([
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
  'rejected',
  'ghosted',
  'withdrawn',
]);

export const PIPELINE_STATUSES: ReadonlySet<JobStatus> = new Set([
  'shortlisted',
  'tailored',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
]);

export const isGoTrackJob = (j: Job): boolean => {
  if (j.match_details?.ai_verdict?.apply_timing === 'future_go_track') return true;
  const lang = (j.match_details?.ai_verdict?.primary_backend_lang || '').toLowerCase();
  if (/\bgo(?:lang)?\b/.test(lang)) return true;
  return /\b(golang|go\s+developer|go\s+engineer|go\/python|python\/go)\b/i.test(j.title || '');
};

export const isAiMatch = (j: Job): boolean => j.match_details?.ai_verdict?.is_true_match === true;

export const isAiMismatch = (j: Job): boolean => j.match_details?.ai_verdict?.is_true_match === false;

export const isClosedOutcome = (j: Job): boolean => CLOSED_OUTCOME_STATUSES.has(j.status);

export const isAppliedOrBeyond = (j: Job): boolean => APPLIED_OR_BEYOND_STATUSES.has(j.status);

export const isVerifiedTier = (j: Job): boolean =>
  j.company_type === 'gcc' || j.company_type === 'established_product';

export const hasHardMismatch = (j: Job): boolean =>
  (j.match_details?.reasons || []).some((r) => /^hard mismatch:/i.test(r));

export const isInPipeline = (j: Job): boolean => PIPELINE_STATUSES.has(j.status);

export const isNeedsJd = (j: Job): boolean => {
  const completeness = j.enrichment?.jd_completeness;
  if (completeness === 'teaser' || completeness === 'short') return true;
  if (completeness === 'full') return false;
  const len = typeof j.jd_len === 'number' ? j.jd_len : (j.jd_raw || '').trim().length;
  return len < 300;
};

export const isFreshDays = (j: Job, days = 3): boolean => {
  const ref = j.date_posted || j.discovered_at;
  if (!ref) return false;
  const ts = new Date(ref).getTime();
  if (Number.isNaN(ts)) return false;
  const ageMs = Date.now() - ts;
  return ageMs >= 0 && ageMs <= days * 24 * 60 * 60 * 1000;
};
