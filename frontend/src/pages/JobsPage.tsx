import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  Columns2,
  Download,
  List,
  MoreHorizontal,
  SlidersHorizontal,
  Sparkles,
  Square,
  Undo2,
  X,
} from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import {
  ATS_TYPES,
  JOB_STATUSES,
  type Contact,
  type Job,
  type JobStatus,
  type ResumeVariant,
  type SkipReason,
  type SourceFacet,
} from '../types';
import { safeHttpUrl, buildReferralSearchUrl } from '../utils/urls';
import { formatAge, toIstFollowUpIso, IST_OFFSET_MS } from '../utils/dates';
import { getScoreTone } from '../utils/jobMeta';
import {
  type QuickFilter,
  APPLIED_OR_BEYOND_STATUSES,
  CLOSED_OUTCOME_STATUSES,
  REJECTED_CLOSED_STATUSES,
  hasHardMismatch,
  isAiMatch,
  isAiMismatch,
  isAppliedOrBeyond,
  isClosedOutcome,
  isFreshDays,
  isInPipeline,
  isVerifiedTier,
} from '../utils/jobFilters';
import { InlineConfirm } from '../components/InlineConfirm';
import { JobsTable } from '../components/JobsTable';
import { PipelineReadingPane } from '../components/PipelineReadingPane';

export type { QuickFilter };
export type JobsViewMode = 'split' | 'table';

interface Props {
  jobs: Job[];
  loading?: boolean;
  search: string;
  onSearchChange: (v: string) => void;
  statusFilter: string;
  onStatusFilterChange: (v: string) => void;
  atsFilter: string;
  onAtsFilterChange: (v: string) => void;
  selectedSources: string[];
  onSelectedSourcesChange: (v: string[]) => void;
  sourceFacets: SourceFacet[];
  sortBy: string;
  onSortByChange: (v: string) => void;
  view?: JobsViewMode;
  onViewChange?: (v: JobsViewMode) => void;
  quickFilter: QuickFilter;
  onQuickFilterChange: (v: QuickFilter) => void;
  hideAiMismatch: boolean;
  onHideAiMismatchChange: (v: boolean) => void;
  onOpenJob: (jobId: number, queueIds?: number[]) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
  selectedJobId?: number | null;
  onSelectedJobIdChange?: (id: number | null) => void;
  resumes?: ResumeVariant[];
  contacts?: Contact[];
  onRequestMarkApplied?: (job: Job) => void;
}

type FreshnessFilter = '' | '3d' | '7d' | 'hide60';
type AiVerdictFilter = '' | 'match' | 'unverified' | 'mismatch';

const MIN_FULL_JD_CHARS = 300;

const SKIP_REASON_CHIPS: { value: SkipReason; label: string }[] = [
  { value: 'stack', label: 'Stack' },
  { value: 'yoe', label: 'YOE' },
  { value: 'comp', label: 'Comp' },
  { value: 'stale', label: 'Stale' },
  { value: 'company', label: 'Company' },
  { value: 'role', label: 'Role' },
];

function getJdLen(j: Job): number {
  return j.jd_len ?? (j.jd_raw || '').trim().length;
}

function getDefaultFollowUpDate(days = 5): string {
  const target = new Date(Date.now() + IST_OFFSET_MS + days * 24 * 60 * 60 * 1000);
  return target.toISOString().slice(0, 10);
}

/**
 * Scope Go Track strictly to go_lang_only / explicit Go-language roles
 * rather than generic AI mismatches.
 */
function isStrictGoTrackJob(j: Job): boolean {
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
    if (/\bgo(?:lang)?\b/.test(lang)) return true;
    return false;
  }
  return /\b(golang|go\s+developer|go\s+engineer|go\/python|python\/go)\b/i.test(j.title || '');
}

function getSplitSignal(
  job: Job,
): { label: string; tone: 'success' | 'info' | 'warning' | 'danger' | 'primary' | 'muted' } | null {
  if (job.status === 'offer') return { label: 'Offer', tone: 'success' };
  if (job.status === 'interview') return { label: 'Interview', tone: 'success' };
  if (job.status === 'screening') return { label: 'Screening', tone: 'primary' };
  if (job.status === 'assessment') return { label: 'Assessment', tone: 'info' };
  if (job.status === 'applied') return { label: 'Applied', tone: 'primary' };
  if (job.status === 'shortlisted') return { label: 'Shortlist', tone: 'warning' };
  if (job.status === 'tailored') return { label: 'Tailored', tone: 'primary' };
  if (isStrictGoTrackJob(job)) return { label: 'Go', tone: 'info' };
  if (getJdLen(job) < MIN_FULL_JD_CHARS) return { label: 'No JD', tone: 'warning' };
  if (isAiMatch(job)) return { label: 'AI ✓', tone: 'success' };
  if (isAiMismatch(job)) return { label: 'AI ✕', tone: 'danger' };
  return null;
}

const SIGNAL_STYLES: Record<
  'success' | 'info' | 'warning' | 'danger' | 'primary' | 'muted',
  { bg: string; color: string }
> = {
  success: { bg: 'var(--success-soft)', color: 'var(--success)' },
  info: { bg: 'var(--info-soft)', color: 'var(--info)' },
  warning: { bg: 'var(--warning-soft)', color: 'var(--warning)' },
  danger: { bg: 'var(--danger-soft)', color: 'var(--danger)' },
  primary: { bg: 'var(--primary-soft)', color: 'var(--primary-soft-text)' },
  muted: { bg: 'var(--surface-alt)', color: 'var(--text-subtle)' },
};

function getScoreBadgeColors(score: number): { background: string; color: string } {
  const tone = getScoreTone(score);
  if (tone === 'high') return { background: 'var(--success-soft)', color: 'var(--success)' };
  if (tone === 'mid') return { background: 'var(--warning-soft)', color: 'var(--warning)' };
  return { background: 'var(--danger-soft)', color: 'var(--danger)' };
}

function canonicalCompanyGroupKey(job: Job): string {
  const explicit = job.canonical_company?.trim().toLowerCase();
  if (explicit) return explicit;
  let s = (job.company_name || 'unknown')
    .trim()
    .toLowerCase()
    .replace(/[.,]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (/^(prime video|amazon web services|aws)\b/.test(s) || /\bprime video\b/.test(s)) return 'amazon';
  if (/^(jp morgan|j p morgan|jpmc)\b/.test(s)) return 'jpmorgan chase';
  if (/^bosch group\b/.test(s)) return 'bosch';
  s = s.replace(/(?:\s+&\s+co|\s+(?:private|pvt|limited|ltd|inc|llc|llp|corp|corporation|india|co))+$/i, '').trim();
  return s || 'unknown';
}

function compactLocationHint(job: Job): string {
  if (job.work_mode && job.work_mode !== 'unknown') {
    return job.work_mode.charAt(0).toUpperCase() + job.work_mode.slice(1);
  }
  const loc = (job.location || '').trim();
  if (!loc) return '';
  if (/bengaluru|bangalore|\bblr\b/i.test(loc)) return '';
  return loc.split(',')[0].trim().slice(0, 18);
}

export function JobsPage({
  jobs,
  loading = false,
  search,
  onSearchChange,
  statusFilter,
  onStatusFilterChange,
  atsFilter,
  onAtsFilterChange,
  selectedSources,
  onSelectedSourcesChange,
  sourceFacets,
  sortBy,
  onSortByChange,
  view,
  onViewChange,
  quickFilter,
  onQuickFilterChange,
  hideAiMismatch,
  onHideAiMismatchChange,
  onOpenJob,
  onRefresh,
  notify,
  selectedJobId,
  onSelectedJobIdChange,
  resumes = [],
  contacts = [],
  onRequestMarkApplied,
}: Props) {
  const [internalView, setInternalView] = useState<JobsViewMode>('split');
  const activeView: JobsViewMode = view === 'table' || view === 'split' ? view : internalView;
  const setView = useCallback(
    (next: JobsViewMode) => {
      if (onViewChange) onViewChange(next);
      else setInternalView(next);
    },
    [onViewChange],
  );

  const [internalSelectedJobId, setInternalSelectedJobId] = useState<number | null>(null);
  const activeSelectedJobId = selectedJobId !== undefined ? selectedJobId : internalSelectedJobId;
  const setSelectedJobId = useCallback(
    (id: number | null) => {
      if (onSelectedJobIdChange) onSelectedJobIdChange(id);
      else setInternalSelectedJobId(id);
    },
    [onSelectedJobIdChange],
  );

  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [bulkStatus, setBulkStatus] = useState<JobStatus>('shortlisted');
  const [bulkResumeId, setBulkResumeId] = useState<string>('');
  const [bulkFollowUpDate, setBulkFollowUpDate] = useState<string>(() => getDefaultFollowUpDate(5));
  const [bulkBusy, setBulkBusy] = useState(false);

  const [showFilters, setShowFilters] = useState(false);
  const [checkingLiveness, setCheckingLiveness] = useState(false);
  const [showSourcePopover, setShowSourcePopover] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);

  const [lastSkipped, setLastSkipped] = useState<{
    id: number;
    title: string;
    company_name: string;
  } | null>(null);
  const [taggingSkip, setTaggingSkip] = useState(false);

  const [capPerCompany, setCapPerCompany] = useState<boolean>(() => {
    try {
      return localStorage.getItem('job_applier_cap_per_co') !== 'false';
    } catch {
      return true;
    }
  });
  const [expandedCompanies, setExpandedCompanies] = useState<Set<string>>(() => new Set());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(() => {
    try {
      const n = Number(localStorage.getItem('job_applier_page_size'));
      return n === 25 || n === 50 || n === 100 ? n : 50;
    } catch {
      return 50;
    }
  });

  const sourcePopoverRef = useRef<HTMLDivElement | null>(null);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const rowRefs = useRef<Map<number, HTMLButtonElement>>(new Map());

  useEffect(() => {
    try {
      localStorage.setItem('job_applier_cap_per_co', String(capPerCompany));
    } catch {
      /* ignore */
    }
  }, [capPerCompany]);
  useEffect(() => {
    try {
      localStorage.setItem('job_applier_page_size', String(pageSize));
    } catch {
      /* ignore */
    }
  }, [pageSize]);

  useEffect(() => {
    if (!lastSkipped) return;
    const t = window.setTimeout(() => setLastSkipped(null), 9000);
    return () => window.clearTimeout(t);
  }, [lastSkipped]);

  useEffect(() => {
    if (!showSourcePopover) return;
    const onDown = (e: MouseEvent) => {
      if (sourcePopoverRef.current && !sourcePopoverRef.current.contains(e.target as Node)) {
        setShowSourcePopover(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setShowSourcePopover(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [showSourcePopover]);

  useEffect(() => {
    if (!showMoreMenu) return;
    const onDown = (e: MouseEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(e.target as Node)) {
        setShowMoreMenu(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setShowMoreMenu(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [showMoreMenu]);

  const groupedFacets = useMemo(() => {
    const groups = new Map<string, SourceFacet[]>();
    for (const f of sourceFacets) {
      const list = groups.get(f.group) || [];
      list.push(f);
      groups.set(f.group, list);
    }
    return Array.from(groups.entries());
  }, [sourceFacets]);

  const toggleSourceKey = (key: string) => {
    onSelectedSourcesChange(
      selectedSources.includes(key)
        ? selectedSources.filter((k) => k !== key)
        : [...selectedSources, key],
    );
  };

  const toggleSourceGroup = (items: SourceFacet[]) => {
    const keys = items.map((i) => i.key);
    const allIn = keys.every((k) => selectedSources.includes(k));
    if (allIn) {
      const drop = new Set(keys);
      onSelectedSourcesChange(selectedSources.filter((k) => !drop.has(k)));
    } else {
      onSelectedSourcesChange(Array.from(new Set([...selectedSources, ...keys])));
    }
  };

  // Continuous Gemini Verify All stage (server-side state survives F5 & tab switches; <=11 RPM guard)
  const sync = useSync();
  const verifyRunning = sync.geminiRunning;
  const gTask = sync.geminiTask;
  const geminiStatusSeqRef = useRef(0);
  const [geminiMeta, setGeminiMeta] = useState<{
    configured: boolean;
    model: string;
    unverified_eligible_count: number;
    rpm_cap: number;
    est_minutes_remaining: number;
  } | null>(null);

  useEffect(() => {
    const seq = ++geminiStatusSeqRef.current;
    api
      .getGeminiStatus()
      .then((g) => {
        if (seq !== geminiStatusSeqRef.current) return;
        setGeminiMeta({
          configured: Boolean(g.configured),
          model: g.model,
          unverified_eligible_count: Number(g.unverified_eligible_count ?? 0),
          rpm_cap: Number(g.rpm_cap ?? 11),
          est_minutes_remaining: Number(g.est_minutes_remaining ?? 0),
        });
      })
      .catch(() => {
        /* ignore transient error */
      });
  }, [sync.refreshTick, verifyRunning]);

  const unvCount = geminiMeta?.unverified_eligible_count ?? 0;
  const verifyPct = gTask.total > 0 ? Math.min(100, Math.round((gTask.done / gTask.total) * 100)) : 5;
  const gLogs = gTask.logs || [];
  const gSummary = !verifyRunning && gTask.summary ? (gTask.summary as Record<string, unknown>) : null;
  const gMatchCnt = gSummary
    ? Number(gSummary.verified ?? 0)
    : gLogs.filter((l) => l.status === 'ok' && l.filtered_out === 0).length;
  const gMismatchCnt = gSummary
    ? Number(gSummary.flagged_mismatch ?? 0)
    : gLogs.filter((l) => l.status === 'ok' && l.filtered_out > 0).length;
  const gErrCnt = gSummary
    ? Array.isArray(gSummary.errors)
      ? gSummary.errors.length
      : Number(gSummary.error_count ?? 0)
    : gLogs.filter((l) => l.status === 'error').length;

  // Secondary filters
  const [tierFilter, setTierFilter] = useState('');
  const [workModeFilter, setWorkModeFilter] = useState('');
  const [freshnessFilter, setFreshnessFilter] = useState<FreshnessFilter>('');
  const [aiVerdictFilter, setAiVerdictFilter] = useState<AiVerdictFilter>('');
  const [comp25Only, setComp25Only] = useState(false);
  const [fullJdOnly, setFullJdOnly] = useState(false);
  const [directAtsOnly, setDirectAtsOnly] = useState(false);
  const [stretch6yOnly, setStretch6yOnly] = useState(false);

  const hideEvergreen60 = freshnessFilter === 'hide60';

  const activeExtraFilterCount = useMemo(() => {
    let n = 0;
    if (tierFilter) n += 1;
    if (workModeFilter) n += 1;
    if (freshnessFilter && freshnessFilter !== 'hide60') n += 1;
    if (aiVerdictFilter) n += 1;
    if (atsFilter) n += 1;
    if (selectedSources.length > 0) n += 1;
    if (statusFilter) n += 1;
    if (comp25Only) n += 1;
    if (fullJdOnly) n += 1;
    if (stretch6yOnly) n += 1;
    return n;
  }, [
    tierFilter,
    workModeFilter,
    freshnessFilter,
    aiVerdictFilter,
    atsFilter,
    selectedSources.length,
    statusFilter,
    comp25Only,
    fullJdOnly,
    stretch6yOnly,
  ]);

  const resetExtraFilters = () => {
    setTierFilter('');
    setWorkModeFilter('');
    setFreshnessFilter('');
    setAiVerdictFilter('');
    onAtsFilterChange('');
    onSelectedSourcesChange([]);
    onStatusFilterChange('');
    setComp25Only(false);
    setFullJdOnly(false);
    setStretch6yOnly(false);
    setDirectAtsOnly(false);
  };

  const allowClosed = CLOSED_OUTCOME_STATUSES.has(statusFilter as JobStatus);
  const allowApplied = APPLIED_OR_BEYOND_STATUSES.has(statusFilter as JobStatus);

  const matchesSecondaryFilters = useCallback(
    (j: Job): boolean => {
      if (tierFilter && j.company_type !== tierFilter) return false;
      if (workModeFilter && j.work_mode !== workModeFilter) return false;
      if (freshnessFilter === '3d' && !isFreshDays(j, 3)) return false;
      if (freshnessFilter === '7d' && !isFreshDays(j, 7)) return false;
      if (
        freshnessFilter === 'hide60' &&
        (j.enrichment?.freshness_flag === 'evergreen_60d_plus' || Boolean(j.enrichment?.evergreen_risk))
      ) {
        return false;
      }
      if (aiVerdictFilter === 'match' && !isAiMatch(j)) return false;
      if (aiVerdictFilter === 'mismatch' && !isAiMismatch(j)) return false;
      if (aiVerdictFilter === 'unverified' && (isAiMatch(j) || isAiMismatch(j))) return false;
      if (comp25Only && !j.enrichment?.est_25l_plus) return false;
      if (fullJdOnly && j.enrichment?.jd_completeness !== 'full') return false;
      if (directAtsOnly && j.primary_apply_kind !== 'direct_ats') return false;
      if (stretch6yOnly && !(j.match_details?.min_yoe === 6 && isVerifiedTier(j))) return false;
      return true;
    },
    [
      tierFilter,
      workModeFilter,
      freshnessFilter,
      aiVerdictFilter,
      comp25Only,
      fullJdOnly,
      directAtsOnly,
      stretch6yOnly,
    ],
  );

  // Base predicate for a pill (also used for live pill counts & exact hidden-applied/closed delta)
  const matchesPill = useCallback(
    (j: Job, pill: QuickFilter, ignoreHidden = false): boolean => {
      if (pill === 'pipeline') return isInPipeline(j);

      const hideClosed = !ignoreHidden && !allowClosed && isClosedOutcome(j);
      const hideApplied = !ignoreHidden && !allowApplied && isAppliedOrBeyond(j);
      const hideListingClosed = !ignoreHidden && !statusFilter && Boolean(j.listing_closed);

      if (pill === 'go') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          isStrictGoTrackJob(j) &&
          !hasHardMismatch(j)
        );
      }

      if (pill === 'needs_jd') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          getJdLen(j) < MIN_FULL_JD_CHARS
        );
      }

      const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
      if (blockMismatch && isAiMismatch(j)) return false;

      if (pill === 'recommended') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          isVerifiedTier(j) &&
          !hasHardMismatch(j) &&
          j.match_score >= 35 &&
          getJdLen(j) >= MIN_FULL_JD_CHARS
        );
      }
      if (pill === 'direct_ats') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          j.primary_apply_kind === 'direct_ats'
        );
      }
      if (pill === 'top') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          j.match_score >= 70 &&
          isVerifiedTier(j)
        );
      }
      if (pill === 'stretch') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          j.match_details?.min_yoe === 6 &&
          isVerifiedTier(j)
        );
      }
      if ((hideApplied || hideClosed || hideListingClosed) && !statusFilter) {
        return false;
      }
      return true;
    },
    [allowClosed, allowApplied, aiVerdictFilter, hideAiMismatch, statusFilter],
  );

  const visibleJobs = useMemo(
    () => jobs.filter((j) => matchesPill(j, quickFilter) && matchesSecondaryFilters(j)),
    [jobs, quickFilter, matchesPill, matchesSecondaryFilters],
  );

  const { mismatchCount, counts } = useMemo(() => {
    let mm = 0;
    const next = {
      recommended: 0,
      top: 0,
      needs_jd: 0,
      direct_ats: 0,
      stretch: 0,
      go: 0,
      pipeline: 0,
      all: 0,
    };
    const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
    const hideAllHidden = !statusFilter;
    for (const j of jobs) {
      const isMm = isAiMismatch(j);
      if (isMm) mm += 1;
      const closedBlocked = !allowClosed && isClosedOutcome(j);
      const appliedBlocked = !allowApplied && isAppliedOrBeyond(j);
      const listingClosedBlocked = !statusFilter && Boolean(j.listing_closed);
      const active = j.is_active !== false;
      const jdLen = getJdLen(j);

      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && isStrictGoTrackJob(j) && !hasHardMismatch(j)) {
        next.go += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && jdLen < MIN_FULL_JD_CHARS) {
        next.needs_jd += 1;
      }
      if (isInPipeline(j)) next.pipeline += 1;
      if (blockMismatch && isMm) continue;
      const verified = isVerifiedTier(j);
      if (
        !closedBlocked &&
        !appliedBlocked &&
        !listingClosedBlocked &&
        active &&
        verified &&
        !hasHardMismatch(j) &&
        j.match_score >= 35 &&
        jdLen >= MIN_FULL_JD_CHARS
      ) {
        next.recommended += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && j.primary_apply_kind === 'direct_ats') {
        next.direct_ats += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && j.match_score >= 70 && verified) {
        next.top += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && j.match_details?.min_yoe === 6 && verified) {
        next.stretch += 1;
      }
      if (!(hideAllHidden && (isAppliedOrBeyond(j) || isClosedOutcome(j) || Boolean(j.listing_closed)))) {
        next.all += 1;
      }
    }
    return { mismatchCount: mm, counts: next };
  }, [jobs, allowClosed, allowApplied, hideAiMismatch, aiVerdictFilter, statusFilter]);

  const { hiddenApplied, hiddenRejected, hiddenSkipped, hiddenListingClosed } = useMemo(() => {
    if ((allowClosed && allowApplied) || quickFilter === 'pipeline') {
      return { hiddenApplied: 0, hiddenRejected: 0, hiddenSkipped: 0, hiddenListingClosed: 0 };
    }
    let appCnt = 0;
    let rej = 0;
    let skip = 0;
    let closedListing = 0;
    for (const j of jobs) {
      if (!matchesSecondaryFilters(j)) continue;
      if (matchesPill(j, quickFilter, false)) continue;
      if (!matchesPill(j, quickFilter, true)) continue;
      if (j.status === 'skipped') skip += 1;
      else if (REJECTED_CLOSED_STATUSES.has(j.status)) rej += 1;
      else if (isAppliedOrBeyond(j)) appCnt += 1;
      else if (j.listing_closed) closedListing += 1;
    }
    return {
      hiddenApplied: appCnt,
      hiddenRejected: rej,
      hiddenSkipped: skip,
      hiddenListingClosed: closedListing,
    };
  }, [jobs, allowClosed, allowApplied, quickFilter, matchesSecondaryFilters, matchesPill]);
  const hiddenClosedCount = hiddenRejected + hiddenSkipped + hiddenListingClosed;

  useEffect(() => {
    setPage(1);
    setExpandedCompanies(new Set());
  }, [
    quickFilter,
    search,
    statusFilter,
    atsFilter,
    selectedSources,
    sortBy,
    hideAiMismatch,
    tierFilter,
    workModeFilter,
    freshnessFilter,
    aiVerdictFilter,
    comp25Only,
    fullJdOnly,
    directAtsOnly,
    stretch6yOnly,
    capPerCompany,
    pageSize,
  ]);

  const { tableRows, companyExpanderAfter } = useMemo(() => {
    const useCap = capPerCompany && !search.trim() && (sortBy === 'acceptability_desc' || sortBy === 'score_desc');
    if (!useCap) {
      return {
        tableRows: visibleJobs,
        companyExpanderAfter: new Map<number, { companyKey: string; companyName: string; hiddenCount: number }>(),
      };
    }
    const perCoCount = new Map<string, number>();
    const totalByCo = new Map<string, number>();
    for (const j of visibleJobs) {
      const key = canonicalCompanyGroupKey(j);
      totalByCo.set(key, (totalByCo.get(key) || 0) + 1);
    }
    const out: Job[] = [];
    const expanders = new Map<number, { companyKey: string; companyName: string; hiddenCount: number }>();
    for (const j of visibleJobs) {
      const key = canonicalCompanyGroupKey(j);
      if (expandedCompanies.has(key)) {
        out.push(j);
        continue;
      }
      const seen = (perCoCount.get(key) || 0) + 1;
      perCoCount.set(key, seen);
      if (seen <= 3) {
        out.push(j);
        if (seen === 3) {
          const extra = (totalByCo.get(key) || 0) - 3;
          if (extra > 0) {
            expanders.set(j.id, {
              companyKey: key,
              companyName: j.company_name || 'Company',
              hiddenCount: extra,
            });
          }
        }
      }
    }
    return { tableRows: out, companyExpanderAfter: expanders };
  }, [visibleJobs, capPerCompany, search, sortBy, expandedCompanies]);

  const totalPages = Math.max(1, Math.ceil(tableRows.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pagedRows = useMemo(
    () => tableRows.slice((safePage - 1) * pageSize, safePage * pageSize),
    [tableRows, safePage, pageSize],
  );

  useEffect(() => {
    if (activeView !== 'split') return;
    if (tableRows.length === 0) {
      if (activeSelectedJobId !== null) setSelectedJobId(null);
      return;
    }
    const stillVisible = activeSelectedJobId !== null && tableRows.some((j) => j.id === activeSelectedJobId);
    if (!stillVisible) {
      const firstId = pagedRows[0]?.id ?? tableRows[0].id;
      setSelectedJobId(firstId);
    }
  }, [activeView, tableRows, pagedRows, activeSelectedJobId, setSelectedJobId]);

  useEffect(() => {
    if (activeView !== 'split' || activeSelectedJobId === null) return;
    const node = rowRefs.current.get(activeSelectedJobId);
    if (node) node.scrollIntoView({ block: 'nearest' });
  }, [activeView, activeSelectedJobId]);

  const activeJob = useMemo(
    () =>
      activeSelectedJobId === null
        ? null
        : tableRows.find((j) => j.id === activeSelectedJobId) ??
          jobs.find((j) => j.id === activeSelectedJobId) ??
          null,
    [activeSelectedJobId, tableRows, jobs],
  );

  const pills: { id: QuickFilter; label: string; title?: string; secondary?: boolean }[] = [
    {
      id: 'recommended',
      label: `Recommended (${counts.recommended})`,
      title: 'Full JD (≥300 chars), match_score ≥35, verified GCC/Product, no hard mismatch',
    },
    {
      id: 'top',
      label: `Strong ≥70% (${counts.top})`,
      title: 'match_score ≥70, verified GCC/Product',
    },
    {
      id: 'needs_jd',
      label: `Needs JD (${counts.needs_jd})`,
      title: 'Stub listings (<300 chars) waiting for full JD fetch or paste',
      secondary: true,
    },
    {
      id: 'go',
      label: `Go Track (${counts.go})`,
      title: 'Strictly Go/Golang-language roles (excludes generic AI mismatches)',
      secondary: true,
    },
    {
      id: 'pipeline',
      label: `Tracked (${counts.pipeline})`,
      title: 'Active tracked roles (shortlisted, tailored, applied, assessment, screening, interview, offer)',
    },
    { id: 'all', label: `All (${counts.all})` },
  ];

  useEffect(() => {
    const visibleSet = new Set(visibleJobs.map((j) => j.id));
    setSelectedIds((prev) => {
      const next = prev.filter((id) => visibleSet.has(id));
      return next.length === prev.length ? prev : next;
    });
  }, [visibleJobs]);

  const tableRowsRef = useRef<Job[]>([]);
  tableRowsRef.current = tableRows;
  const lastActiveIndexRef = useRef<number>(-1);
  if (activeSelectedJobId !== null) {
    const foundIdx = tableRows.findIndex((j) => j.id === activeSelectedJobId);
    if (foundIdx >= 0) lastActiveIndexRef.current = foundIdx;
  }

  const jobsByIdRef = useRef<Map<number, Job>>(new Map());
  jobsByIdRef.current = useMemo(() => {
    const map = new Map<number, Job>();
    for (const j of jobs) map.set(j.id, j);
    return map;
  }, [jobs]);

  const handleMoveStatus = useCallback(
    async (jobId: number, status: JobStatus) => {
      const existing = jobsByIdRef.current.get(jobId);
      const payload: Partial<Job> = { status };
      if (existing?.status === 'skipped' && status !== 'skipped') {
        payload.skip_reason = '';
      }
      try {
        await api.updateJob(jobId, payload);
        if (status === 'skipped' && existing) {
          setLastSkipped({
            id: existing.id,
            title: existing.title,
            company_name: existing.company_name,
          });
          notify(`Skipped ${existing.title}. Tag a reason above or Undo.`);
        } else {
          if (status !== 'skipped' && lastSkipped?.id === jobId) setLastSkipped(null);
          notify(`Moved to ${status}.`);
        }
        onRefresh();
      } catch (err) {
        notify(err instanceof Error ? err.message : 'Status update failed', true);
        throw err;
      }
    },
    [notify, onRefresh, lastSkipped?.id],
  );

  const handleTagSkipReason = useCallback(
    async (reason: SkipReason) => {
      if (!lastSkipped || taggingSkip) return;
      setTaggingSkip(true);
      try {
        await api.updateJob(lastSkipped.id, { status: 'skipped', skip_reason: reason });
        const label = SKIP_REASON_CHIPS.find((c) => c.value === reason)?.label || reason;
        notify(`Skip reason saved: ${label}.`);
        setLastSkipped(null);
        onRefresh();
      } catch (err) {
        notify(err instanceof Error ? err.message : 'Failed to save skip reason', true);
      } finally {
        setTaggingSkip(false);
      }
    },
    [lastSkipped, taggingSkip, notify, onRefresh],
  );

  const handleUndoSkip = useCallback(async () => {
    if (!lastSkipped || taggingSkip) return;
    setTaggingSkip(true);
    try {
      const restoreId = lastSkipped.id;
      await api.updateJob(restoreId, { status: 'discovered', skip_reason: '' });
      setLastSkipped(null);
      setSelectedJobId(restoreId);
      notify(`Restored ${lastSkipped.title}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to undo skip', true);
    } finally {
      setTaggingSkip(false);
    }
  }, [lastSkipped, taggingSkip, notify, onRefresh, setSelectedJobId]);

  const handleQuickStatus = useCallback(
    async (job: Job, status: JobStatus) => {
      if (status === 'applied' && onRequestMarkApplied) {
        onRequestMarkApplied(job);
        return;
      }
      await handleMoveStatus(job.id, status);
    },
    [onRequestMarkApplied, handleMoveStatus],
  );

  const handleAdvanceFrom = useCallback(
    (fromId: number | null) => {
      const rows = tableRowsRef.current;
      if (rows.length === 0) {
        setSelectedJobId(null);
        return;
      }
      const foundIdx = fromId === null ? -1 : rows.findIndex((j) => j.id === fromId);
      const idx = foundIdx >= 0 ? foundIdx : Math.min(lastActiveIndexRef.current, rows.length - 1);
      const nextIdx =
        foundIdx >= 0
          ? foundIdx + 1 < rows.length
            ? foundIdx + 1
            : foundIdx > 0
              ? foundIdx - 1
              : 0
          : Math.max(0, idx);
      const nextJob = rows[nextIdx];
      if (nextJob && nextJob.id !== fromId) {
        const nextPage = Math.floor(nextIdx / pageSize) + 1;
        if (nextPage !== safePage) setPage(nextPage);
        setSelectedJobId(nextJob.id);
      } else if (rows.length === 1 && rows[0].id === fromId) {
        setSelectedJobId(null);
      }
    },
    [pageSize, safePage, setSelectedJobId],
  );

  const handleMoveSelectionBy = useCallback(
    (delta: number) => {
      const rows = tableRowsRef.current;
      if (rows.length === 0) return;
      const currIdx = activeSelectedJobId === null ? -1 : rows.findIndex((j) => j.id === activeSelectedJobId);
      const nextIdx = currIdx < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, currIdx + delta));
      const target = rows[nextIdx];
      if (!target) return;
      const nextPage = Math.floor(nextIdx / pageSize) + 1;
      if (nextPage !== safePage) setPage(nextPage);
      setSelectedJobId(target.id);
    },
    [activeSelectedJobId, pageSize, safePage, setSelectedJobId],
  );

  // Keyboard triage for Split-Pane mode (consistent await-then-advance for skip)
  useEffect(() => {
    if (activeView !== 'split') return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (showSourcePopover || showMoreMenu) return;
      const openDialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
      if (openDialogs.some((d) => !sourcePopoverRef.current?.contains(d) && !moreMenuRef.current?.contains(d))) {
        return;
      }
      const target = e.target as HTMLElement | null;
      const tag = (target?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return;

      const key = e.key.toLowerCase();
      if (key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        handleMoveSelectionBy(1);
        return;
      }
      if (key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        handleMoveSelectionBy(-1);
        return;
      }
      if (e.repeat || !activeJob) return;
      if (key === 's') {
        e.preventDefault();
        const isShort = activeJob.status === 'shortlisted' || activeJob.status === 'tailored';
        void handleQuickStatus(activeJob, isShort ? 'discovered' : 'shortlisted').catch(() => {});
      } else if (key === 'x') {
        e.preventDefault();
        const skipId = activeJob.id;
        void handleQuickStatus(activeJob, 'skipped')
          .then(() => handleAdvanceFrom(skipId))
          .catch(() => {});
      } else if (key === 'a') {
        e.preventDefault();
        if (onRequestMarkApplied) onRequestMarkApplied(activeJob);
        else void handleMoveStatus(activeJob.id, 'applied').catch(() => {});
      } else if (key === 'r') {
        e.preventDefault();
        const url = safeHttpUrl(
          buildReferralSearchUrl(activeJob.company_name, activeJob.enrichment?.referral_search_url),
        );
        if (url) {
          window.open(url, '_blank', 'noopener,noreferrer');
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    activeView,
    showSourcePopover,
    showMoreMenu,
    activeJob,
    handleMoveSelectionBy,
    handleQuickStatus,
    handleAdvanceFrom,
    onRequestMarkApplied,
    handleMoveStatus,
  ]);

  const handleToggleSelect = useCallback((id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);

  const handleOpenJobWithQueue = useCallback(
    (id: number) => {
      onOpenJob(
        id,
        tableRowsRef.current.map((j) => j.id),
      );
    },
    [onOpenJob],
  );

  const handleExpandCompany = useCallback((coKey: string) => {
    setExpandedCompanies((prev) => {
      const next = new Set(prev);
      next.add(coKey);
      return next;
    });
  }, []);

  const handleBulkApply = async () => {
    if (selectedIds.length === 0 || bulkBusy) return;
    setBulkBusy(true);
    try {
      if (bulkStatus === 'applied' && (bulkResumeId !== '' || bulkFollowUpDate !== '')) {
        const followUpIso = bulkFollowUpDate ? toIstFollowUpIso(bulkFollowUpDate) : null;
        const resumeVariantId = bulkResumeId === '' ? null : Number(bulkResumeId);
        let ok = 0;
        let failed = 0;
        for (const id of selectedIds) {
          try {
            await api.saveApplication(id, {
              resume_variant_id: resumeVariantId,
              cover_letter: '',
              submitted_qa: [],
              confirmation_id: '',
              applied_at: new Date().toISOString(),
              follow_up_at: followUpIso,
              notes: '',
              mark_applied: true,
            });
            ok += 1;
          } catch {
            failed += 1;
          }
        }
        if (failed > 0) {
          notify(`Marked ${ok} applied (${failed} failed).`, true);
        } else {
          notify(`Marked ${ok} job(s) applied${followUpIso ? ` with follow-up ${bulkFollowUpDate}` : ''}.`);
        }
      } else {
        const res = await api.bulkStatus(selectedIds, bulkStatus);
        notify(`Updated ${res.updated} job(s) to ${bulkStatus}.`);
      }
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Bulk update failed', true);
    } finally {
      setBulkBusy(false);
    }
  };

  const skipReasonStrip = lastSkipped && (
    <div
      role="status"
      aria-live="polite"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 8,
        flexWrap: 'wrap',
        padding: '6px 12px',
        borderRadius: 10,
        border: '1px solid var(--border)',
        background: 'var(--surface)',
        fontSize: 12,
        flexShrink: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0 }}>
        <span className="muted" style={{ whiteSpace: 'nowrap' }}>
          Skipped <strong style={{ color: 'var(--text)' }}>{lastSkipped.company_name}</strong> — why?
        </span>
        {SKIP_REASON_CHIPS.map((chip) => (
          <button
            key={chip.value}
            type="button"
            className="btn btn-sm"
            disabled={taggingSkip}
            onClick={() => void handleTagSkipReason(chip.value)}
            style={{
              minHeight: 28,
              height: 28,
              padding: '0 10px',
              fontSize: 11.5,
              fontWeight: 500,
            }}
          >
            {chip.label}
          </button>
        ))}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={taggingSkip}
          onClick={() => void handleUndoSkip()}
          style={{ minHeight: 28, height: 28, padding: '0 8px', fontSize: 11.5 }}
        >
          <Undo2 size={12} /> Undo
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-label="Dismiss skip reason prompt"
          onClick={() => setLastSkipped(null)}
          style={{ minHeight: 28, height: 28, minWidth: 28, padding: 0 }}
        >
          <X size={13} />
        </button>
      </div>
    </div>
  );

  const geminiProgressBanner = (verifyRunning ||
    gTask.status === 'completed' ||
    gTask.status === 'cancelled' ||
    gTask.status === 'failed') && (
    <div
      className="card"
      style={{
        padding: '8px 12px',
        flexShrink: 0,
        borderColor: verifyRunning
          ? 'var(--primary)'
          : gTask.status === 'failed'
            ? 'var(--danger)'
            : gTask.status === 'cancelled'
              ? 'var(--warning)'
              : 'var(--success)',
        background: verifyRunning
          ? 'var(--primary-soft)'
          : gTask.status === 'failed'
            ? 'var(--danger-soft)'
            : gTask.status === 'cancelled'
              ? 'var(--warning-soft)'
              : 'var(--success-soft)',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 8,
          fontSize: 12,
          marginBottom: verifyRunning ? 5 : 0,
          flexWrap: 'wrap',
        }}
      >
        <span>
          <strong>
            {verifyRunning
              ? `Gemini AI Verification (${gTask.done} / ${gTask.total || '?'} · ${verifyPct}%)`
              : gTask.status === 'failed'
                ? 'Gemini Verification failed'
                : gTask.status === 'cancelled'
                  ? `Gemini Verification paused (${gTask.done}/${gTask.total})`
                  : `Gemini Verification complete (${gTask.done}/${gTask.total})`}
          </strong>
          <span style={{ marginLeft: 8, opacity: 0.88 }}>
            {verifyRunning
              ? `· ${gTask.current_label || gTask.phase} · ≤${geminiMeta?.rpm_cap ?? 11} RPM`
              : gTask.status === 'failed'
                ? `· ${gTask.error}`
                : `· ${gMatchCnt} Match · ${gMismatchCnt} Mismatch${gErrCnt ? ` · ${gErrCnt} error(s)` : ''}`}
          </span>
        </span>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {verifyRunning ? (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => sync.cancelGeminiVerify()}
              style={{ color: 'var(--danger)', minHeight: 28, height: 28 }}
            >
              <Square size={11} /> Stop
            </button>
          ) : (
            <>
              {unvCount > 0 && (
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  onClick={() => sync.startVerifyAi(0)}
                  style={{ minHeight: 28, height: 28 }}
                >
                  <Sparkles size={11} /> Resume ({unvCount})
                </button>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => sync.clearGeminiLogs()}
                aria-label="Dismiss Gemini status"
                style={{ padding: '0 6px', minHeight: 28, height: 28, minWidth: 28 }}
              >
                <X size={13} />
              </button>
            </>
          )}
        </div>
      </div>
      {verifyRunning && (
        <div style={{ width: '100%', height: 5, background: 'var(--surface)', borderRadius: 999, overflow: 'hidden' }}>
          <div
            style={{
              width: `${verifyPct}%`,
              height: '100%',
              background: 'var(--primary)',
              borderRadius: 999,
              transition: 'width 0.3s ease',
            }}
          />
        </div>
      )}
    </div>
  );

  const filterDrawer = showFilters && (
    <div className="filter-panel" role="region" aria-label="Advanced job filters" style={{ marginBottom: 4, flexShrink: 0 }}>
      <div className="filter-grid">
        <div className="filter-field">
          <label htmlFor="flt-tier">Company Tier</label>
          <select id="flt-tier" value={tierFilter} onChange={(e) => setTierFilter(e.target.value)}>
            <option value="">All Tiers</option>
            <option value="gcc">GCC Only</option>
            <option value="established_product">Established Product</option>
            <option value="early_or_unverified">Early / Unverified</option>
            <option value="service">Service / Blocked</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-ai">AI Verdict</label>
          <select id="flt-ai" value={aiVerdictFilter} onChange={(e) => setAiVerdictFilter(e.target.value as AiVerdictFilter)}>
            <option value="">Use Hide toggle</option>
            <option value="match">AI: Match Only</option>
            <option value="unverified">Unverified Only</option>
            <option value="mismatch">AI: Mismatch Only</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-mode">Work Mode</label>
          <select id="flt-mode" value={workModeFilter} onChange={(e) => setWorkModeFilter(e.target.value)}>
            <option value="">Any Mode</option>
            <option value="hybrid">Hybrid</option>
            <option value="onsite">Onsite</option>
            <option value="remote">Remote</option>
            <option value="unknown">Unknown</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-fresh">Freshness</label>
          <select id="flt-fresh" value={freshnessFilter} onChange={(e) => setFreshnessFilter(e.target.value as FreshnessFilter)}>
            <option value="">Any Freshness</option>
            <option value="3d">Fresh ≤3d</option>
            <option value="7d">Recent ≤7d</option>
            <option value="hide60">Hide &gt;60d old</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-src">ATS Platform</label>
          <select id="flt-src" value={atsFilter} onChange={(e) => onAtsFilterChange(e.target.value)}>
            <option value="">All Platforms</option>
            {ATS_TYPES.map((a) => (
              <option key={a} value={a}>{a}</option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-status">Status</label>
          <select id="flt-status" value={statusFilter} onChange={(e) => onStatusFilterChange(e.target.value)}>
            <option value="">All Statuses</option>
            {JOB_STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-sort">Sort</label>
          <select
            id="flt-sort"
            value={sortBy}
            onChange={(e) => onSortByChange(e.target.value)}
            title="Best Chance sorts by acceptance_score (match + YOE + freshness + direct ATS + comp tier)"
          >
            <option value="acceptability_desc">Best Chance</option>
            <option value="score_desc">Highest Match</option>
            <option value="updated_desc">Recently Updated</option>
            <option value="discovered_desc">Newest Discovered</option>
            <option value="company_asc">Company A–Z</option>
          </select>
        </div>
      </div>
      <div className="filter-footer">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <label className={`toggle-chip ${stretch6yOnly ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={stretch6yOnly} onChange={(e) => setStretch6yOnly(e.target.checked)} />
            Stretch 6y ({counts.stretch})
          </label>
          <label className={`toggle-chip ${comp25Only ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={comp25Only} onChange={(e) => setComp25Only(e.target.checked)} />
            Est. ≥₹25L
          </label>
          <label className={`toggle-chip ${fullJdOnly ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={fullJdOnly} onChange={(e) => setFullJdOnly(e.target.checked)} />
            Full JD only
          </label>
          <button
            type="button"
            className="btn btn-sm"
            style={{ height: 30, minHeight: 28, whiteSpace: 'nowrap' }}
            disabled={checkingLiveness}
            title="Check up to 30 older (>14d) or undated active jobs via official APIs / soft-404 check"
            onClick={async () => {
              setCheckingLiveness(true);
              try {
                const r = await api.recheckLiveness(30, 14);
                notify(
                  `Liveness check: ${r.checked} checked, ${r.still_live} live, ${r.marked_closed} closed (${r.deactivated} deactivated, ${r.skipped_cooldown} cooldown).`,
                );
                onRefresh();
              } catch (err) {
                notify(err instanceof Error ? err.message : 'Liveness check failed', true);
              } finally {
                setCheckingLiveness(false);
              }
            }}
          >
            {checkingLiveness ? 'Checking…' : 'Recheck Liveness'}
          </button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span className="muted tabular">
            Showing <strong>{visibleJobs.length}</strong> of {jobs.length} jobs
          </span>
          {(activeExtraFilterCount > 0 || directAtsOnly || hideEvergreen60) && (
            <button type="button" className="btn btn-ghost btn-sm" style={{ minHeight: 28 }} onClick={resetExtraFilters}>
              <X size={13} /> Reset filters
            </button>
          )}
          <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => setShowFilters(false)}>
            Done
          </button>
        </div>
      </div>
    </div>
  );

  const capActive = capPerCompany && !search.trim() && (sortBy === 'acceptability_desc' || sortBy === 'score_desc');
  const collapsedByCompany = Math.max(0, visibleJobs.length - tableRows.length);

  // Two crisp rows at both 1440×900 and 1280×720
  const sharedToolbar = (
    <div
      className="rd-split-toolbar"
      style={{ gap: 6, overflow: 'visible', position: 'relative', zIndex: 10 }}
    >
      {/* Row 1: Primary/secondary quick filter pills + hidden summary + Verify All */}
      <div
        className="quick-pills jobs-pills"
        style={{
          marginBottom: 0,
          gap: 5,
          flexWrap: 'nowrap',
          overflowX: 'auto',
          scrollbarWidth: 'none',
        }}
      >
        {pills.map((p) => (
          <button
            key={p.id}
            type="button"
            className={`pill-btn ${quickFilter === p.id ? 'active' : ''}`}
            title={p.title}
            aria-pressed={quickFilter === p.id}
            onClick={() => onQuickFilterChange(p.id)}
            style={{
              minHeight: 28,
              height: 28,
              padding: '0 10px',
              fontSize: 12,
              flexShrink: 0,
              ...(p.secondary && quickFilter !== p.id ? { color: 'var(--text-subtle)' } : {}),
            }}
          >
            {p.label}
          </button>
        ))}

        {/* If navigated here via legacy quickFilter='direct_ats' or 'stretch', expose a clear indicator */}
        {(quickFilter === 'direct_ats' || quickFilter === 'stretch') && (
          <button
            type="button"
            className="pill-btn active"
            style={{ minHeight: 28, height: 28, padding: '0 10px', fontSize: 12, flexShrink: 0 }}
            onClick={() => onQuickFilterChange('recommended')}
            title="Click to return to Recommended"
          >
            {quickFilter === 'direct_ats' ? `Direct ATS (${counts.direct_ats})` : `Stretch 6y (${counts.stretch})`} ×
          </button>
        )}

        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0, paddingLeft: 6 }}>
          {(hiddenApplied > 0 || hiddenClosedCount > 0) && (
            <span
              className="muted tabular"
              style={{ fontSize: 11.5, whiteSpace: 'nowrap' }}
              title={`Open Applications, Tracked tab, or select Status in Filters (${hiddenApplied} applied/in-progress, ${hiddenRejected} rejected/withdrawn/ghosted, ${hiddenSkipped} skipped${hiddenListingClosed > 0 ? `, ${hiddenListingClosed} listing closed` : ''})`}
            >
              {[
                hiddenApplied > 0 ? `${hiddenApplied} applied` : '',
                hiddenClosedCount > 0 ? `${hiddenClosedCount} closed` : '',
              ]
                .filter(Boolean)
                .join(' · ')}{' '}
              hidden
            </span>
          )}
          {geminiMeta?.configured &&
            (verifyRunning ? (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => sync.cancelGeminiVerify()}
                style={{ color: 'var(--danger)', whiteSpace: 'nowrap', minHeight: 28, height: 28, padding: '0 10px', fontSize: 11.5 }}
              >
                <Square size={11} /> Stop ({gTask.done}/{gTask.total || '?'})
              </button>
            ) : (
              <button
                type="button"
                className={`btn btn-sm ${unvCount > 0 ? 'btn-primary' : ''}`}
                disabled={unvCount === 0}
                onClick={() => sync.startVerifyAi(0)}
                style={{ whiteSpace: 'nowrap', minHeight: 28, height: 28, padding: '0 10px', fontSize: 11.5 }}
                title={
                  unvCount > 0
                    ? `Verifies all full-JD (≥300 chars) roles at ≤${geminiMeta.rpm_cap} RPM (~${geminiMeta.est_minutes_remaining}m).`
                    : 'All eligible full-JD roles are verified by Gemini.'
                }
              >
                <Sparkles size={12} /> {unvCount > 0 ? `Verify All (${unvCount})` : 'All Verified'}
              </button>
            ))}
        </div>
      </div>

      {/* Row 2: Search + toggles + Sort + Sources + Filters + Overflow(CSV) + Split|Table */}
      <div
        className="toolbar jobs-toolbar"
        style={{ marginBottom: 0, gap: 5, flexWrap: 'nowrap', overflow: 'visible' }}
      >
        <input
          type="search"
          aria-label="Search jobs by title or company"
          placeholder="Search title, company…"
          style={{ minWidth: 120, flex: '1 1 140px', maxWidth: 220, height: 30, fontSize: 12, padding: '0 11px' }}
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        <label
          className={`toggle-chip ${directAtsOnly ? 'active' : ''}`}
          title={`Show Direct ATS postings only (${counts.direct_ats})`}
          style={{ height: 30, minHeight: 28, padding: '0 9px', gap: 5, fontSize: 11.5, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={directAtsOnly}
            onChange={(e) => setDirectAtsOnly(e.target.checked)}
          />
          <span>Direct ATS</span>
        </label>
        <label
          className={`toggle-chip ${hideAiMismatch ? 'active' : ''} ${aiVerdictFilter ? 'disabled' : ''}`}
          title={`Hide AI Mismatch roles (${mismatchCount})`}
          style={{ height: 30, minHeight: 28, padding: '0 9px', gap: 5, fontSize: 11.5, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={hideAiMismatch}
            disabled={Boolean(aiVerdictFilter)}
            onChange={(e) => onHideAiMismatchChange(e.target.checked)}
          />
          <span>Hide AI ✕</span>
          <span className="tabular" style={{ opacity: 0.78 }}>({mismatchCount})</span>
        </label>
        <label
          className={`toggle-chip ${hideEvergreen60 ? 'active' : ''}`}
          title="Hide >60d Evergreen / stale roles"
          style={{ height: 30, minHeight: 28, padding: '0 9px', gap: 5, fontSize: 11.5, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={hideEvergreen60}
            onChange={(e) => setFreshnessFilter(e.target.checked ? 'hide60' : '')}
          />
          <span>Hide &gt;60d</span>
        </label>
        <label
          className={`toggle-chip ${capPerCompany ? 'active' : ''} ${!capActive && capPerCompany ? 'disabled' : ''}`}
          title={
            capActive
              ? `Up to 3 roles per company inline${collapsedByCompany > 0 ? ` — ${collapsedByCompany} collapsed.` : '.'}`
              : 'Clear search and sort by Best Chance or Highest Match to enable Max 3/co.'
          }
          style={{ height: 30, minHeight: 28, padding: '0 9px', gap: 5, fontSize: 11.5, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={capPerCompany}
            onChange={(e) => setCapPerCompany(e.target.checked)}
          />
          <span>Max 3/co</span>
        </label>
        <select
          value={sortBy}
          onChange={(e) => onSortByChange(e.target.value)}
          aria-label="Sort jobs"
          title="Best Chance sorts by acceptance_score"
          style={{ width: 'auto', minWidth: 108, height: 30, fontSize: 11.5, padding: '0 24px 0 9px', flexShrink: 0 }}
        >
          <option value="acceptability_desc">Best Chance</option>
          <option value="score_desc">Highest Match</option>
          <option value="updated_desc">Updated</option>
          <option value="discovered_desc">Newest</option>
          <option value="company_asc">Company A–Z</option>
        </select>

        {/* Sources popover anchored right: 0 to avoid clipping */}
        <div ref={sourcePopoverRef} style={{ position: 'relative', flexShrink: 0 }}>
          <button
            type="button"
            className="btn btn-sm"
            aria-expanded={showSourcePopover}
            aria-haspopup="dialog"
            onClick={() => {
              setShowMoreMenu(false);
              setShowSourcePopover((v) => !v);
            }}
            style={{
              height: 30,
              minHeight: 28,
              padding: '0 9px',
              fontSize: 11.5,
              whiteSpace: 'nowrap',
              ...(selectedSources.length > 0
                ? {
                    background: 'var(--primary-soft)',
                    color: 'var(--primary-soft-text)',
                    borderColor: 'var(--primary)',
                    fontWeight: 600,
                  }
                : {}),
            }}
          >
            Sources{selectedSources.length > 0 ? ` (${selectedSources.length})` : ''}
            <ChevronDown size={12} />
          </button>
          {showSourcePopover && (
            <div
              className="card"
              role="dialog"
              aria-label="Filter by sources"
              style={{
                position: 'absolute',
                top: 'calc(100% + 6px)',
                right: 0,
                left: 'auto',
                zIndex: 'var(--z-popover, 40)' as unknown as number,
                width: 300,
                maxHeight: 'min(380px, calc(100vh - 200px))',
                overflowY: 'auto',
                padding: '10px 12px',
                boxShadow: 'var(--rd-shadow-float)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong style={{ fontSize: 12.5 }}>Filter by Source</strong>
                <div style={{ display: 'flex', gap: 6 }}>
                  {selectedSources.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: '0 6px', minHeight: 28, fontSize: 11.5 }}
                      onClick={() => onSelectedSourcesChange([])}
                    >
                      Clear all
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ padding: '0 6px', minHeight: 28, fontSize: 11.5 }}
                    onClick={() => setShowSourcePopover(false)}
                  >
                    Done
                  </button>
                </div>
              </div>
              {groupedFacets.length === 0 ? (
                <div className="muted" style={{ fontSize: 12 }}>No sources indexed yet.</div>
              ) : (
                groupedFacets.map(([group, items]) => {
                  const allIn = items.every((i) => selectedSources.includes(i.key));
                  return (
                    <div key={group} style={{ marginBottom: 10 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                        <span className="muted" style={{ fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                          {group}
                        </span>
                        <button
                          type="button"
                          className="btn-link"
                          style={{ fontSize: 11 }}
                          onClick={() => toggleSourceGroup(items)}
                        >
                          {allIn ? 'Clear' : 'Select group'}
                        </button>
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                        {items.map((f) => (
                          <label
                            key={f.key}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 8,
                              padding: '4px 6px',
                              borderRadius: 8,
                              cursor: 'pointer',
                              fontSize: 12.5,
                              background: selectedSources.includes(f.key) ? 'var(--primary-soft)' : 'transparent',
                            }}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                              <input
                                type="checkbox"
                                checked={selectedSources.includes(f.key)}
                                onChange={() => toggleSourceKey(f.key)}
                              />
                              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                                {f.label}
                              </span>
                            </span>
                            <span className="muted tabular" style={{ fontSize: 11.5 }}>{f.count}</span>
                          </label>
                        ))}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </div>

        <button
          type="button"
          className="btn btn-sm"
          style={{
            height: 30,
            minHeight: 28,
            padding: '0 9px',
            fontSize: 11.5,
            flexShrink: 0,
            ...(showFilters || activeExtraFilterCount > 0
              ? {
                  background: 'var(--primary-soft)',
                  color: 'var(--primary-soft-text)',
                  borderColor: 'var(--primary)',
                  fontWeight: 600,
                }
              : {}),
          }}
          onClick={() => setShowFilters((s) => !s)}
          aria-expanded={showFilters}
        >
          <SlidersHorizontal size={13} />
          Filters{activeExtraFilterCount > 0 ? ` (${activeExtraFilterCount})` : ''}
        </button>

        {/* Overflow menu containing CSV export */}
        <div ref={moreMenuRef} style={{ position: 'relative', flexShrink: 0 }}>
          <button
            type="button"
            className="btn btn-sm"
            aria-label="More actions"
            aria-expanded={showMoreMenu}
            aria-haspopup="menu"
            title="More actions (Export CSV)"
            onClick={() => {
              setShowSourcePopover(false);
              setShowMoreMenu((v) => !v);
            }}
            style={{ height: 30, minHeight: 28, minWidth: 30, padding: '0 6px' }}
          >
            <MoreHorizontal size={14} />
          </button>
          {showMoreMenu && (
            <div
              className="card"
              role="menu"
              style={{
                position: 'absolute',
                top: 'calc(100% + 6px)',
                right: 0,
                zIndex: 'var(--z-popover, 40)' as unknown as number,
                minWidth: 164,
                padding: 6,
                boxShadow: 'var(--rd-shadow-float)',
              }}
            >
              <a
                href="/api/jobs/export/csv"
                role="menuitem"
                className="btn btn-ghost btn-sm"
                style={{ width: '100%', justifyContent: 'flex-start', minHeight: 30 }}
                onClick={() => setShowMoreMenu(false)}
              >
                <Download size={13} /> Export CSV
              </a>
            </div>
          )}
        </div>

        <div
          className="segmented"
          role="group"
          aria-label="View mode"
          style={{ marginLeft: 'auto', flexShrink: 0, height: 30 }}
        >
          <button
            type="button"
            className={activeView === 'split' ? 'active' : ''}
            aria-pressed={activeView === 'split'}
            onClick={() => setView('split')}
            style={{ padding: '0 9px', fontSize: 11.5 }}
          >
            <Columns2 size={13} /> Split
          </button>
          <button
            type="button"
            className={activeView === 'table' ? 'active' : ''}
            aria-pressed={activeView === 'table'}
            onClick={() => setView('table')}
            style={{ padding: '0 9px', fontSize: 11.5 }}
          >
            <List size={13} /> Table
          </button>
        </div>
      </div>
    </div>
  );

  const handleRequestAppliedFallback = useCallback(
    (job: Job) => {
      if (onRequestMarkApplied) onRequestMarkApplied(job);
      else void handleMoveStatus(job.id, 'applied').catch(() => {});
    },
    [onRequestMarkApplied, handleMoveStatus],
  );

  if (activeView === 'split') {
    return (
      <div className="rd-split-shell">
        {sharedToolbar}
        {skipReasonStrip}
        {geminiProgressBanner}
        {filterDrawer}

        <div className="rd-split-panes">
          {/* Left Queue Pane */}
          <div className="rd-split-list" role="region" aria-label="Job queue">
            {loading && jobs.length === 0 ? (
              <div className="rd-empty" style={{ padding: '28px 16px' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Loading pipeline…</div>
                <div className="muted" style={{ fontSize: 12.5 }}>Fetching active roles and rankings.</div>
              </div>
            ) : tableRows.length === 0 ? (
              <div className="rd-empty" style={{ padding: '28px 16px' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
                <div className="muted" style={{ fontSize: 12.5 }}>
                  Try checking &ldquo;Needs JD&rdquo;, switching to &ldquo;All&rdquo;, or resetting filters.
                </div>
              </div>
            ) : (
              <>
                <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
                  {pagedRows.map((job) => {
                    const isSelected = job.id === activeSelectedJobId;
                    const md = job.match_details;
                    const av = md?.ai_verdict;
                    const acc = md?.acceptance_score ?? job.match_score;
                    const scoreStyle = getScoreBadgeColors(acc);
                    const scoreTooltip = [
                      `Best Chance: ${acc}%`,
                      `Rule: ${md?.rule_score ?? job.match_score}%`,
                      av ? `AI: ${av.is_true_match ? 'Match' : 'Mismatch'} (${av.fit_score}%)` : '',
                      `Freshness: ${job.enrichment?.freshness_flag ? job.enrichment.freshness_flag.replace(/_/g, ' ') : formatAge(job.date_posted || job.discovered_at)}`,
                    ]
                      .filter(Boolean)
                      .join(' · ');
                    const signal = getSplitSignal(job);
                    const locHint = compactLocationHint(job);
                    const expander = companyExpanderAfter.get(job.id);

                    return (
                      <Fragment key={job.id}>
                        <button
                          type="button"
                          ref={(el) => {
                            if (el) rowRefs.current.set(job.id, el);
                            else rowRefs.current.delete(job.id);
                          }}
                          className={`rd-split-row${isSelected ? ' selected' : ''}`}
                          aria-current={isSelected ? 'true' : undefined}
                          onClick={() => setSelectedJobId(job.id)}
                        >
                          <span
                            className="rd-split-score tabular"
                            title={scoreTooltip}
                            style={scoreStyle}
                          >
                            {acc}
                          </span>

                          <span className="rd-split-row-body">
                            <span className="rd-split-row-title" title={job.title}>
                              {job.title}
                            </span>
                            <span className="rd-split-row-sub">
                              {job.company_name}
                              {locHint ? ` · ${locHint}` : ''}
                            </span>
                          </span>

                          {signal && (
                            <span
                              className="rd-split-signal"
                              style={{
                                background: SIGNAL_STYLES[signal.tone].bg,
                                color: SIGNAL_STYLES[signal.tone].color,
                                padding: '2px 7px',
                                borderRadius: 999,
                                fontWeight: 600,
                              }}
                            >
                              {signal.label}
                            </span>
                          )}
                        </button>

                        {expander && (
                          <div
                            style={{
                              padding: '5px 12px',
                              borderBottom: '1px solid var(--rd-hairline)',
                              background: 'var(--surface-alt)',
                            }}
                          >
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              style={{ fontSize: 11.5, padding: '0 8px', minHeight: 28, height: 28, color: 'var(--primary)' }}
                              onClick={() => handleExpandCompany(expander.companyKey)}
                            >
                              {expander.companyName} · +{expander.hiddenCount} more — Show all
                            </button>
                          </div>
                        )}
                      </Fragment>
                    );
                  })}
                </div>

                {/* Pagination + Hotkey Legend Footer */}
                <div
                  style={{
                    borderTop: '1px solid var(--border)',
                    padding: '8px 10px',
                    background: 'var(--surface)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                    flexShrink: 0,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, fontSize: 11.5 }}>
                    <span
                      className="muted tabular"
                      title={`${tableRows.length} shown${tableRows.length < visibleJobs.length ? ` (${visibleJobs.length - tableRows.length} collapsed by Max 3/co)` : ''}`}
                    >
                      Page {safePage}/{totalPages} · {tableRows.length}
                    </span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <select
                        value={pageSize}
                        onChange={(e) => setPageSize(Number(e.target.value))}
                        aria-label="Rows per page"
                        style={{ width: 'auto', minWidth: 64, height: 28, fontSize: 11, padding: '0 22px 0 7px' }}
                      >
                        <option value={25}>25</option>
                        <option value={50}>50</option>
                        <option value={100}>100</option>
                      </select>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ minHeight: 28, height: 28, padding: '0 8px', fontSize: 11.5 }}
                        disabled={safePage <= 1}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ minHeight: 28, height: 28, padding: '0 8px', fontSize: 11.5 }}
                        disabled={safePage >= totalPages}
                        onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                      >
                        Next
                      </button>
                    </div>
                  </div>
                  <div className="rd-kbd-hint" aria-label="Keyboard shortcuts">
                    j/k Move · s Shortlist · x Skip · a Apply · r Referral
                  </div>
                </div>
              </>
            )}
          </div>

          {/* Right Reading Pane */}
          <div className="rd-split-detail">
            <PipelineReadingPane
              jobId={activeSelectedJobId}
              summaryJob={activeJob}
              resumes={resumes}
              contacts={contacts}
              onOpenFullDrawer={handleOpenJobWithQueue}
              onRequestMarkApplied={handleRequestAppliedFallback}
              onQuickStatus={handleQuickStatus}
              onAdvanceNext={() => handleAdvanceFrom(activeSelectedJobId)}
              onChanged={onRefresh}
              notify={notify}
            />
          </div>
        </div>
      </div>
    );
  }

  const bulkNeedsConfirm = bulkStatus === 'applied' || bulkStatus === 'skipped' || bulkStatus === 'rejected';

  return (
    <div className="rd-table-shell">
      {sharedToolbar}
      {skipReasonStrip}
      {geminiProgressBanner}
      {filterDrawer}

      {selectedIds.length > 0 && (
        <div
          className="card"
          role="region"
          aria-label="Bulk job actions"
          style={{ padding: '10px 14px', display: 'flex', flexDirection: 'column', gap: 8 }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span className="tabular" style={{ fontWeight: 600 }}>{selectedIds.length} selected</span>
            <select
              aria-label="Bulk target status"
              value={bulkStatus}
              onChange={(e) => setBulkStatus(e.target.value as JobStatus)}
              style={{ height: 30, fontSize: 12 }}
            >
              {JOB_STATUSES.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>

            {bulkStatus === 'applied' && (
              <>
                <select
                  aria-label="Bulk application resume"
                  value={bulkResumeId}
                  onChange={(e) => setBulkResumeId(e.target.value)}
                  style={{ height: 30, fontSize: 12, maxWidth: 200 }}
                >
                  <option value="">Resume (optional)</option>
                  {resumes.map((r) => (
                    <option key={r.id} value={String(r.id)}>
                      {r.name}
                    </option>
                  ))}
                </select>
                <input
                  type="date"
                  aria-label="Bulk follow-up date"
                  value={bulkFollowUpDate}
                  onChange={(e) => setBulkFollowUpDate(e.target.value)}
                  style={{ height: 30, fontSize: 12 }}
                />
              </>
            )}

            {bulkNeedsConfirm ? (
              <InlineConfirm
                label="Apply Status"
                confirmLabel={`Mark ${selectedIds.length} ${bulkStatus}`}
                variant={bulkStatus === 'rejected' ? 'danger' : bulkStatus === 'skipped' ? 'warning' : 'secondary'}
                disabled={bulkBusy}
                onConfirm={handleBulkApply}
                ariaLabel={`Confirm bulk status change to ${bulkStatus}`}
              />
            ) : (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ minHeight: 28 }}
                disabled={bulkBusy}
                onClick={handleBulkApply}
              >
                {bulkBusy ? 'Updating…' : 'Apply Status'}
              </button>
            )}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minHeight: 28 }}
              disabled={bulkBusy}
              onClick={() => setSelectedIds([])}
            >
              Clear
            </button>
          </div>
          {bulkStatus === 'applied' && (
            <div style={{ fontSize: 11.5, color: 'var(--warning)' }}>
              Bulk Applied marks {selectedIds.length} role(s) applied using the optional resume &amp; follow-up above (without individual Q&amp;A or cover letters). Leave both blank to run the backend bulk status upsert.
            </div>
          )}
        </div>
      )}

      {loading && jobs.length === 0 ? (
        <div className="card empty-state">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Loading pipeline…</div>
          <div className="muted">Fetching active roles, match scores, and source facets.</div>
        </div>
      ) : visibleJobs.length === 0 ? (
        <div className="card empty-state">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
          <div className="muted">
            Try checking &ldquo;Needs JD&rdquo;, switching to &ldquo;All&rdquo;, or resetting filters.
          </div>
        </div>
      ) : (
        <>
          <JobsTable
            jobs={pagedRows}
            selectedIds={selectedIds}
            onToggleSelect={handleToggleSelect}
            onToggleSelectAll={() =>
              setSelectedIds((prev) => {
                const pageIds = pagedRows.map((j) => j.id);
                const pageSet = new Set(pageIds);
                const allIn = pageIds.length > 0 && pageIds.every((id) => prev.includes(id));
                return allIn ? prev.filter((id) => !pageSet.has(id)) : Array.from(new Set([...prev, ...pageIds]));
              })
            }
            onOpenJob={handleOpenJobWithQueue}
            onMoveStatus={(id, st) => {
              void handleMoveStatus(id, st).catch(() => {});
            }}
            onRequestMarkApplied={onRequestMarkApplied}
            companyExpanderAfter={companyExpanderAfter}
            onExpandCompany={handleExpandCompany}
          />
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 8,
              fontSize: 12.5,
            }}
          >
            <span className="muted tabular">
              Showing {tableRows.length === 0 ? 0 : (safePage - 1) * pageSize + 1}–
              {Math.min(safePage * pageSize, tableRows.length)} of {tableRows.length}
              {tableRows.length < visibleJobs.length
                ? ` (${visibleJobs.length - tableRows.length} collapsed by Max 3/co)`
                : ''}{' '}
              · Page {safePage} of {totalPages}
            </span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <select
                value={pageSize}
                onChange={(e) => setPageSize(Number(e.target.value))}
                aria-label="Rows per page"
                style={{ width: 'auto', minWidth: 88, height: 30, fontSize: 12 }}
              >
                <option value={25}>25 / page</option>
                <option value={50}>50 / page</option>
                <option value={100}>100 / page</option>
              </select>
              <button
                type="button"
                className="btn btn-sm"
                style={{ minHeight: 28 }}
                disabled={safePage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                ← Prev
              </button>
              <button
                type="button"
                className="btn btn-sm"
                style={{ minHeight: 28 }}
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next →
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
