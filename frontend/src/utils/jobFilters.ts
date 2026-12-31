import type { Job, JobStatus } from '../types';

export type QuickFilter =
  | 'recommended'
  | 'top'
  | 'direct_ats'
  | 'stretch'
  | 'go'
  | 'referral_requested'
  | 'pipeline'
  | 'needs_jd'
  | 'all';

export type JdTier = 'short' | 'teaser' | 'full';

export const MIN_FULL_JD_CHARS = 300;
export const FULL_JD_CHARS = 1000;
export const STRONG_SCORE_THRESHOLD = 70;

export const JOB_SORT_OPTIONS = [
  { value: 'acceptability_desc', label: 'Best Chance' },
  { value: 'score_desc', label: 'Highest Fit' },
  { value: 'updated_desc', label: 'Updated' },
  { value: 'discovered_desc', label: 'Newest' },
  { value: 'company_asc', label: 'Company A–Z' },
] as const;

export function getEffectiveChance(job: Pick<Job, 'match_score' | 'match_details'>): number {
  return job.match_details?.acceptance_score ?? job.match_score ?? 0;
}

export const QUICK_FILTERS: readonly QuickFilter[] = [
  'recommended',
  'top',
  'direct_ats',
  'stretch',
  'go',
  'referral_requested',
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
  'referral_requested',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
]);

const DETERMINISTIC_STACK_CLAIM_RE =
  /no\s+node\.?js|typescript.*or\s+python\s+backend\s+required|python\s+backend\s+required|hard\s+mismatch:.*(?:stack|lang|node|typescript|python|java|go|ruby|php|c#|\.net)|missing\s+(?:core|required|backend)\s+stack/i;

export function getJobJdLength(job: Job): number {
  return typeof job.jd_len === 'number' ? job.jd_len : (job.jd_raw || '').trim().length;
}

export function getJdTier(len: number): JdTier {
  if (len < MIN_FULL_JD_CHARS) return 'short';
  if (len < FULL_JD_CHARS) return 'teaser';
  return 'full';
}

export function isThinJdStackClaim(text: string | null | undefined): boolean {
  if (!text) return false;
  return DETERMINISTIC_STACK_CLAIM_RE.test(text);
}

/**
 * Single canonical Go Track predicate — scoped strictly to Go/Golang-language roles
 * rather than generic AI mismatches.
 */
export const isGoTrackJob = (j: Job): boolean => {
  const av = j.match_details?.ai_verdict;
  if (av) {
    const rr = (av.reject_reason || '').toLowerCase();
    const lang = (av.primary_backend_lang || '').toLowerCase();
    if (rr === 'go_lang_only') return true;
    if (av.apply_timing === 'future_go_track') {
      return (
        /\bgo(?:lang)?\b/.test(lang) ||
        /\bgo(?:_lang_only|lang)?\b/.test(rr) ||
        /\b(golang|go\s+developer|go\s+engineer|go\/python|python\/go)\b/i.test(j.title || '')
      );
    }
    // Verified true matches listing Go alongside Java/Python/etc. are normal matches, not Go Track.
    if (av.is_true_match === false && /^\s*go(?:lang)?\s*$/i.test(lang)) return true;
    return false;
  }
  return /\b(golang|go\s+developer|go\s+engineer|go\/python|python\/go)\b/i.test(j.title || '');
};

export const isAiMatch = (j: Job): boolean => j.match_details?.ai_verdict?.is_true_match === true;

export const isAiMismatch = (j: Job): boolean => j.match_details?.ai_verdict?.is_true_match === false;

export const isSuppressedStubVerdict = (j: Job): boolean => {
  if (getJobJdLength(j) >= MIN_FULL_JD_CHARS) return false;
  const av = j.match_details?.ai_verdict;
  if (!av) return false;
  const rawVerdictText = av.verdict || av.reject_reason || '';
  return (
    isThinJdStackClaim(rawVerdictText) ||
    (av.verification_basis === 'stub_metadata' && !av.is_true_match)
  );
};

export const isVisibleAiMismatch = (j: Job): boolean =>
  isAiMismatch(j) && !isSuppressedStubVerdict(j);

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
  return getJdTier(getJobJdLength(j)) === 'short';
};

export const isFreshDays = (j: Job, days = 3): boolean => {
  const ref = j.date_posted || j.discovered_at;
  if (!ref) return false;
  const ts = new Date(ref).getTime();
  if (Number.isNaN(ts)) return false;
  const ageMs = Date.now() - ts;
  return ageMs >= 0 && ageMs <= days * 24 * 60 * 60 * 1000;
};
