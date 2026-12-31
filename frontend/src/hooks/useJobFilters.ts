import { useCallback, useEffect, useMemo, useState } from 'react';
import type { Job, JobStatus } from '../types';
import {
  type QuickFilter,
  APPLIED_OR_BEYOND_STATUSES,
  CLOSED_OUTCOME_STATUSES,
  MIN_FULL_JD_CHARS,
  REJECTED_CLOSED_STATUSES,
  STRONG_SCORE_THRESHOLD,
  getEffectiveChance,
  getJobJdLength,
  hasHardMismatch,
  isAiMatch,
  isAiMismatch,
  isAppliedOrBeyond,
  isClosedOutcome,
  isFreshDays,
  isGoTrackJob,
  isInPipeline,
  isVerifiedTier,
  isVisibleAiMismatch,
} from '../utils/jobFilters';

export type FreshnessFilter = '' | '3d' | '7d' | 'hide60';
export type AiVerdictFilter = '' | 'match' | 'unverified' | 'mismatch';

export function canonicalCompanyGroupKey(job: Job): string {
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

export interface UseJobFiltersParams {
  jobs: Job[];
  quickFilter: QuickFilter;
  search: string;
  statusFilter: string;
  atsFilter: string;
  selectedSources: string[];
  sortBy: string;
  hideAiMismatch: boolean;
  onAtsFilterChange: (v: string) => void;
  onSelectedSourcesChange: (v: string[]) => void;
  onStatusFilterChange: (v: string) => void;
}

export function useJobFilters({
  jobs,
  quickFilter,
  search,
  statusFilter,
  atsFilter,
  selectedSources,
  sortBy,
  hideAiMismatch,
  onAtsFilterChange,
  onSelectedSourcesChange,
  onStatusFilterChange,
}: UseJobFiltersParams) {
  const [tierFilter, setTierFilter] = useState('');
  const [workModeFilter, setWorkModeFilter] = useState('');
  const [freshnessFilter, setFreshnessFilter] = useState<FreshnessFilter>('');
  const [aiVerdictFilter, setAiVerdictFilter] = useState<AiVerdictFilter>('');
  const [comp25Only, setComp25Only] = useState(false);
  const [fullJdOnly, setFullJdOnly] = useState(false);
  const [directAtsOnly, setDirectAtsOnly] = useState(false);
  const [stretch6yOnly, setStretch6yOnly] = useState(false);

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

  const hideEvergreen60 = freshnessFilter === 'hide60';

  const activeExtraFilterCount = useMemo(() => {
    let n = 0;
    if (tierFilter) n += 1;
    if (workModeFilter) n += 1;
    if (freshnessFilter) n += 1;
    if (aiVerdictFilter) n += 1;
    if (atsFilter) n += 1;
    if (selectedSources.length > 0) n += 1;
    if (statusFilter) n += 1;
    if (comp25Only) n += 1;
    if (fullJdOnly) n += 1;
    if (stretch6yOnly) n += 1;
    if (!capPerCompany) n += 1;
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
    capPerCompany,
  ]);

  const resetExtraFilters = useCallback(() => {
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
    setCapPerCompany(true);
  }, [onAtsFilterChange, onSelectedSourcesChange, onStatusFilterChange]);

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

  // Stop Hide mismatches from hiding <300c stub_metadata verdicts suppressed by JobDecisionStrip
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
          isGoTrackJob(j) &&
          !hasHardMismatch(j)
        );
      }

      if (pill === 'needs_jd') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          getJobJdLength(j) < MIN_FULL_JD_CHARS
        );
      }

      const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
      if (blockMismatch && isVisibleAiMismatch(j)) return false;

      if (pill === 'recommended') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          isVerifiedTier(j) &&
          !isGoTrackJob(j) &&
          !hasHardMismatch(j) &&
          j.match_score >= 35 &&
          getJobJdLength(j) >= MIN_FULL_JD_CHARS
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
      if (pill === 'referral_requested') {
        return j.status === 'referral_requested' && !hideClosed && !hideListingClosed;
      }
      if (pill === 'top') {
        return (
          !hideClosed &&
          !hideApplied &&
          !hideListingClosed &&
          j.is_active !== false &&
          getEffectiveChance(j) >= STRONG_SCORE_THRESHOLD &&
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
      referral_requested: 0,
      pipeline: 0,
      all: 0,
    };
    const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
    const hideAllHidden = !statusFilter;
    for (const j of jobs) {
      const isVisibleMm = isVisibleAiMismatch(j);
      if (isVisibleMm) mm += 1;
      const closedBlocked = !allowClosed && isClosedOutcome(j);
      const appliedBlocked = !allowApplied && isAppliedOrBeyond(j);
      const listingClosedBlocked = !statusFilter && Boolean(j.listing_closed);
      const active = j.is_active !== false;
      const jdLen = getJobJdLength(j);

      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && isGoTrackJob(j) && !hasHardMismatch(j)) {
        next.go += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && jdLen < MIN_FULL_JD_CHARS) {
        next.needs_jd += 1;
      }
      if (j.status === 'referral_requested' && !closedBlocked && !listingClosedBlocked) {
        next.referral_requested += 1;
      }
      if (isInPipeline(j)) next.pipeline += 1;
      if (blockMismatch && isVisibleMm) continue;
      const verified = isVerifiedTier(j);
      if (
        !closedBlocked &&
        !appliedBlocked &&
        !listingClosedBlocked &&
        active &&
        verified &&
        !isGoTrackJob(j) &&
        !hasHardMismatch(j) &&
        j.match_score >= 35 &&
        jdLen >= MIN_FULL_JD_CHARS
      ) {
        next.recommended += 1;
      }
      if (!closedBlocked && !appliedBlocked && !listingClosedBlocked && active && j.primary_apply_kind === 'direct_ats') {
        next.direct_ats += 1;
      }
      if (
        !closedBlocked &&
        !appliedBlocked &&
        !listingClosedBlocked &&
        active &&
        getEffectiveChance(j) >= STRONG_SCORE_THRESHOLD &&
        verified
      ) {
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

  const handleExpandCompany = useCallback((coKey: string) => {
    setExpandedCompanies((prev) => {
      const next = new Set(prev);
      next.add(coKey);
      return next;
    });
  }, []);

  const capActive = capPerCompany && !search.trim() && (sortBy === 'acceptability_desc' || sortBy === 'score_desc');
  const collapsedByCompany = Math.max(0, visibleJobs.length - tableRows.length);

  return {
    tierFilter,
    setTierFilter,
    workModeFilter,
    setWorkModeFilter,
    freshnessFilter,
    setFreshnessFilter,
    aiVerdictFilter,
    setAiVerdictFilter,
    comp25Only,
    setComp25Only,
    fullJdOnly,
    setFullJdOnly,
    directAtsOnly,
    setDirectAtsOnly,
    stretch6yOnly,
    setStretch6yOnly,
    hideEvergreen60,
    capPerCompany,
    setCapPerCompany,
    capActive,
    collapsedByCompany,
    activeExtraFilterCount,
    resetExtraFilters,
    visibleJobs,
    mismatchCount,
    counts,
    hiddenApplied,
    hiddenRejected,
    hiddenSkipped,
    hiddenListingClosed,
    hiddenClosedCount: hiddenRejected + hiddenSkipped + hiddenListingClosed,
    tableRows,
    companyExpanderAfter,
    handleExpandCompany,
    page: safePage,
    setPage,
    pageSize,
    setPageSize,
    totalPages,
    pagedRows,
  };
}
