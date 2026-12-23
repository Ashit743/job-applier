import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, Columns2, Download, List, SlidersHorizontal, Sparkles, Square, X } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import {
  ATS_TYPES,
  JOB_STATUSES,
  type Contact,
  type Job,
  type JobStatus,
  type ResumeVariant,
  type SourceFacet,
} from '../types';
import {
  CLOSED_OUTCOME_STATUSES,
  REJECTED_CLOSED_STATUSES,
  hasHardMismatch,
  isAiMatch,
  isAiMismatch,
  isClosedOutcome,
  isFreshDays,
  isGoTrackJob,
  isInPipeline,
  isVerifiedTier,
} from '../utils/jobFilters';
import { JobsTable } from '../components/JobsTable';
import { PipelineReadingPane, buildReferralSearchUrl } from '../components/PipelineReadingPane';

export type QuickFilter = 'recommended' | 'top' | 'direct_ats' | 'stretch' | 'go' | 'pipeline' | 'all';
export type JobsViewMode = 'split' | 'table';

interface Props {
  jobs: Job[];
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

function getSplitSignal(job: Job): { label: string; tone: 'success' | 'info' | 'warning' | 'danger' | 'primary' | 'muted' } | null {
  if (job.status === 'offer') return { label: 'Offer', tone: 'success' };
  if (job.status === 'interview') return { label: 'Interview', tone: 'success' };
  if (job.status === 'screening') return { label: 'Screening', tone: 'primary' };
  if (job.status === 'assessment') return { label: 'Assessment', tone: 'info' };
  if (job.status === 'applied') return { label: 'Applied', tone: 'primary' };
  if (job.status === 'shortlisted') return { label: 'Shortlist', tone: 'warning' };
  if (job.status === 'tailored') return { label: 'Tailored', tone: 'primary' };
  if (isGoTrackJob(job)) return { label: 'Go', tone: 'info' };
  const jdLen = job.jd_len ?? (job.jd_raw || '').trim().length;
  if (jdLen < 300) return { label: 'No JD', tone: 'warning' };
  if (isAiMatch(job)) return { label: 'AI ✓', tone: 'success' };
  if (isAiMismatch(job)) return { label: 'AI ✕', tone: 'danger' };
  return null;
}

const SIGNAL_STYLES: Record<'success' | 'info' | 'warning' | 'danger' | 'primary' | 'muted', { bg: string; color: string }> = {
  success: { bg: 'var(--success-soft)', color: 'var(--success)' },
  info: { bg: 'var(--info-soft)', color: 'var(--info)' },
  warning: { bg: 'var(--warning-soft)', color: 'var(--warning)' },
  danger: { bg: 'var(--danger-soft)', color: 'var(--danger)' },
  primary: { bg: 'var(--primary-soft)', color: 'var(--primary-soft-text)' },
  muted: { bg: 'var(--surface-alt)', color: 'var(--text-subtle)' },
};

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
  const setView = useCallback((next: JobsViewMode) => {
    if (onViewChange) onViewChange(next);
    else setInternalView(next);
  }, [onViewChange]);

  const [internalSelectedJobId, setInternalSelectedJobId] = useState<number | null>(null);
  const activeSelectedJobId = selectedJobId !== undefined ? selectedJobId : internalSelectedJobId;
  const setSelectedJobId = useCallback((id: number | null) => {
    if (onSelectedJobIdChange) onSelectedJobIdChange(id);
    else setInternalSelectedJobId(id);
  }, [onSelectedJobIdChange]);

  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [bulkStatus, setBulkStatus] = useState<JobStatus>('shortlisted');
  const [showFilters, setShowFilters] = useState(false);
  const [checkingLiveness, setCheckingLiveness] = useState(false);
  const [showSourcePopover, setShowSourcePopover] = useState(false);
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
  const rowRefs = useRef<Map<number, HTMLButtonElement>>(new Map());

  useEffect(() => {
    try { localStorage.setItem('job_applier_cap_per_co', String(capPerCompany)); } catch { /* ignore */ }
  }, [capPerCompany]);
  useEffect(() => {
    try { localStorage.setItem('job_applier_page_size', String(pageSize)); } catch { /* ignore */ }
  }, [pageSize]);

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
    api.getGeminiStatus()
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
      .catch(() => { /* ignore transient error */ });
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
    ? (Array.isArray(gSummary.errors) ? gSummary.errors.length : Number(gSummary.error_count ?? 0))
    : gLogs.filter((l) => l.status === 'error').length;

  // Secondary filters live inside the collapsible "Filters" tray so the default toolbar stays clean
  const [tierFilter, setTierFilter] = useState('');
  const [workModeFilter, setWorkModeFilter] = useState('');
  const [freshnessFilter, setFreshnessFilter] = useState<FreshnessFilter>('');
  const [aiVerdictFilter, setAiVerdictFilter] = useState<AiVerdictFilter>('');
  const [comp25Only, setComp25Only] = useState(false);
  const [fullJdOnly, setFullJdOnly] = useState(false);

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
    return n;
  }, [tierFilter, workModeFilter, freshnessFilter, aiVerdictFilter, atsFilter, selectedSources.length, statusFilter, comp25Only, fullJdOnly]);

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
  };

  const allowClosed = CLOSED_OUTCOME_STATUSES.has(statusFilter as JobStatus);

  const matchesSecondaryFilters = useCallback(
    (j: Job): boolean => {
      if (tierFilter && j.company_type !== tierFilter) return false;
      if (workModeFilter && j.work_mode !== workModeFilter) return false;
      if (freshnessFilter === '3d' && !isFreshDays(j, 3)) return false;
      if (freshnessFilter === '7d' && !isFreshDays(j, 7)) return false;
      if (freshnessFilter === 'hide60' && j.enrichment?.freshness_flag === 'evergreen_60d_plus') return false;
      if (aiVerdictFilter === 'match' && !isAiMatch(j)) return false;
      if (aiVerdictFilter === 'mismatch' && !isAiMismatch(j)) return false;
      if (aiVerdictFilter === 'unverified' && (isAiMatch(j) || isAiMismatch(j))) return false;
      if (comp25Only && !j.enrichment?.est_25l_plus) return false;
      if (fullJdOnly && j.enrichment?.jd_completeness !== 'full') return false;
      return true;
    },
    [tierFilter, workModeFilter, freshnessFilter, aiVerdictFilter, comp25Only, fullJdOnly],
  );

  // Base predicate for a pill (also used for live pill counts & exact hidden-closed delta!)
  const matchesPill = useCallback(
    (j: Job, pill: QuickFilter, ignoreClosed = false): boolean => {
      const skipClosedFilter = ignoreClosed || allowClosed;
      if (pill === 'go') {
        return (skipClosedFilter || !isClosedOutcome(j)) && j.is_active !== false && isGoTrackJob(j) && !hasHardMismatch(j);
      }
      if (pill === 'pipeline') return isInPipeline(j);

      const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
      if (blockMismatch && isAiMismatch(j)) return false;

      if (pill === 'recommended') {
        return (
          (skipClosedFilter || !isClosedOutcome(j)) &&
          j.is_active !== false &&
          isVerifiedTier(j) &&
          !hasHardMismatch(j) &&
          j.match_score >= 35
        );
      }
      if (pill === 'direct_ats') {
        return (skipClosedFilter || !isClosedOutcome(j)) && j.is_active !== false && j.primary_apply_kind === 'direct_ats';
      }
      if (pill === 'top') {
        return (skipClosedFilter || !isClosedOutcome(j)) && j.is_active !== false && j.match_score >= 70 && isVerifiedTier(j);
      }
      if (pill === 'stretch') {
        return (skipClosedFilter || !isClosedOutcome(j)) && j.is_active !== false && j.match_details?.min_yoe === 6 && isVerifiedTier(j);
      }
      if (
        !skipClosedFilter &&
        sortBy === 'acceptability_desc' &&
        !statusFilter &&
        REJECTED_CLOSED_STATUSES.has(j.status)
      ) {
        return false;
      }
      return true;
    },
    [allowClosed, aiVerdictFilter, hideAiMismatch, sortBy, statusFilter],
  );

  const visibleJobs = useMemo(
    () => jobs.filter((j) => matchesPill(j, quickFilter) && matchesSecondaryFilters(j)),
    [jobs, quickFilter, matchesPill, matchesSecondaryFilters],
  );

  const { mismatchCount, counts } = useMemo(() => {
    let mm = 0;
    const next = { recommended: 0, top: 0, direct_ats: 0, stretch: 0, go: 0, pipeline: 0, all: 0 };
    const blockMismatch = aiVerdictFilter === '' ? hideAiMismatch : false;
    const hideRejectedAll = !allowClosed && sortBy === 'acceptability_desc' && !statusFilter;
    for (const j of jobs) {
      const isMm = isAiMismatch(j);
      if (isMm) mm += 1;
      const closedBlocked = !allowClosed && isClosedOutcome(j);
      const active = j.is_active !== false;
      if (!closedBlocked && active && isGoTrackJob(j) && !hasHardMismatch(j)) next.go += 1;
      if (isInPipeline(j)) next.pipeline += 1;
      if (blockMismatch && isMm) continue;
      const verified = isVerifiedTier(j);
      if (!closedBlocked && active && verified && !hasHardMismatch(j) && j.match_score >= 35) next.recommended += 1;
      if (!closedBlocked && active && j.primary_apply_kind === 'direct_ats') next.direct_ats += 1;
      if (!closedBlocked && active && j.match_score >= 70 && verified) next.top += 1;
      if (!closedBlocked && active && j.match_details?.min_yoe === 6 && verified) next.stretch += 1;
      if (!(hideRejectedAll && REJECTED_CLOSED_STATUSES.has(j.status))) next.all += 1;
    }
    return { mismatchCount: mm, counts: next };
  }, [jobs, allowClosed, hideAiMismatch, aiVerdictFilter, sortBy, statusFilter]);

  const { hiddenRejected, hiddenSkipped } = useMemo(() => {
    if (allowClosed || quickFilter === 'pipeline') return { hiddenRejected: 0, hiddenSkipped: 0 };
    let rej = 0;
    let skip = 0;
    for (const j of jobs) {
      if (!matchesSecondaryFilters(j)) continue;
      if (matchesPill(j, quickFilter, false)) continue;
      if (!matchesPill(j, quickFilter, true)) continue;
      if (j.status === 'skipped') skip += 1;
      else if (REJECTED_CLOSED_STATUSES.has(j.status)) rej += 1;
    }
    return { hiddenRejected: rej, hiddenSkipped: skip };
  }, [jobs, allowClosed, quickFilter, matchesSecondaryFilters, matchesPill]);
  const hiddenClosedCount = hiddenRejected + hiddenSkipped;

  useEffect(() => {
    setPage(1);
    setExpandedCompanies(new Set());
  }, [quickFilter, search, statusFilter, atsFilter, selectedSources, sortBy, hideAiMismatch, tierFilter, workModeFilter, freshnessFilter, aiVerdictFilter, comp25Only, fullJdOnly, capPerCompany, pageSize]);

  const { tableRows, companyExpanderAfter } = useMemo(() => {
    const useCap = capPerCompany && !search.trim() && (sortBy === 'acceptability_desc' || sortBy === 'score_desc');
    if (!useCap) {
      return { tableRows: visibleJobs, companyExpanderAfter: new Map<number, { companyKey: string; companyName: string; hiddenCount: number }>() };
    }
    const perCoCount = new Map<string, number>();
    const totalByCo = new Map<string, number>();
    for (const j of visibleJobs) {
      const key = (j.company_name || 'unknown').trim().toLowerCase();
      totalByCo.set(key, (totalByCo.get(key) || 0) + 1);
    }
    const out: Job[] = [];
    const expanders = new Map<number, { companyKey: string; companyName: string; hiddenCount: number }>();
    for (const j of visibleJobs) {
      const key = (j.company_name || 'unknown').trim().toLowerCase();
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
            expanders.set(j.id, { companyKey: key, companyName: j.company_name || 'Company', hiddenCount: extra });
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

  // Auto-select first visible job in Split mode when none selected or current job is filtered out.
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
    () => (activeSelectedJobId === null ? null : tableRows.find((j) => j.id === activeSelectedJobId) ?? jobs.find((j) => j.id === activeSelectedJobId) ?? null),
    [activeSelectedJobId, tableRows, jobs],
  );

  const pills: { id: QuickFilter; label: string }[] = [
    { id: 'recommended', label: `Recommended (${counts.recommended})` },
    { id: 'top', label: `Strong ≥70% (${counts.top})` },
    { id: 'direct_ats', label: `Direct ATS (${counts.direct_ats})` },
    { id: 'stretch', label: `Stretch 6y (${counts.stretch})` },
    { id: 'go', label: `Go Track (${counts.go})` },
    { id: 'pipeline', label: `Pipeline (${counts.pipeline})` },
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

  const handleMoveStatus = useCallback(async (jobId: number, status: JobStatus) => {
    try {
      await api.updateJob(jobId, { status });
      notify(`Moved to ${status}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Status update failed', true);
    }
  }, [notify, onRefresh]);

  const handleQuickStatus = useCallback(async (job: Job, status: JobStatus) => {
    if (status === 'applied' && onRequestMarkApplied) {
      onRequestMarkApplied(job);
      return;
    }
    await handleMoveStatus(job.id, status);
  }, [onRequestMarkApplied, handleMoveStatus]);

  const handleAdvanceFrom = useCallback((fromId: number | null) => {
    const rows = tableRowsRef.current;
    if (rows.length === 0) {
      setSelectedJobId(null);
      return;
    }
    const foundIdx = fromId === null ? -1 : rows.findIndex((j) => j.id === fromId);
    const idx = foundIdx >= 0 ? foundIdx : Math.min(lastActiveIndexRef.current, rows.length - 1);
    const nextIdx = foundIdx >= 0
      ? (foundIdx + 1 < rows.length ? foundIdx + 1 : foundIdx > 0 ? foundIdx - 1 : 0)
      : Math.max(0, idx);
    const nextJob = rows[nextIdx];
    if (nextJob && nextJob.id !== fromId) {
      const nextPage = Math.floor(nextIdx / pageSize) + 1;
      if (nextPage !== safePage) setPage(nextPage);
      setSelectedJobId(nextJob.id);
    } else if (rows.length === 1 && rows[0].id === fromId) {
      setSelectedJobId(null);
    }
  }, [pageSize, safePage, setSelectedJobId]);

  const handleMoveSelectionBy = useCallback((delta: number) => {
    const rows = tableRowsRef.current;
    if (rows.length === 0) return;
    const currIdx = activeSelectedJobId === null ? -1 : rows.findIndex((j) => j.id === activeSelectedJobId);
    const nextIdx = currIdx < 0
      ? 0
      : Math.max(0, Math.min(rows.length - 1, currIdx + delta));
    const target = rows[nextIdx];
    if (!target) return;
    const nextPage = Math.floor(nextIdx / pageSize) + 1;
    if (nextPage !== safePage) setPage(nextPage);
    setSelectedJobId(target.id);
  }, [activeSelectedJobId, pageSize, safePage, setSelectedJobId]);

  // Keyboard triage for Split-Pane mode
  useEffect(() => {
    if (activeView !== 'split') return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (showSourcePopover) return;
      const openDialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
      if (openDialogs.some((d) => !sourcePopoverRef.current?.contains(d))) return;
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
        handleQuickStatus(activeJob, isShort ? 'discovered' : 'shortlisted');
      } else if (key === 'x') {
        e.preventDefault();
        const skipId = activeJob.id;
        handleAdvanceFrom(skipId);
        handleQuickStatus(activeJob, 'skipped');
      } else if (key === 'a') {
        e.preventDefault();
        if (onRequestMarkApplied) onRequestMarkApplied(activeJob);
        else handleMoveStatus(activeJob.id, 'applied');
      } else if (key === 'r') {
        e.preventDefault();
        const url = buildReferralSearchUrl(activeJob.company_name, activeJob.enrichment?.referral_search_url);
        try {
          const parsed = new URL(url);
          if (parsed.protocol === 'https:' && (parsed.hostname === 'www.linkedin.com' || parsed.hostname.endsWith('.linkedin.com'))) {
            window.open(parsed.toString(), '_blank', 'noopener,noreferrer');
          }
        } catch {
          // ignore invalid URL
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeView, showSourcePopover, activeJob, handleMoveSelectionBy, handleQuickStatus, handleAdvanceFrom, onRequestMarkApplied, handleMoveStatus]);

  const handleToggleSelect = useCallback((id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);

  const handleOpenJobWithQueue = useCallback((id: number) => {
    onOpenJob(id, tableRowsRef.current.map((j) => j.id));
  }, [onOpenJob]);

  const handleExpandCompany = useCallback((coKey: string) => {
    setExpandedCompanies((prev) => {
      const next = new Set(prev);
      next.add(coKey);
      return next;
    });
  }, []);

  const handleBulkApply = async () => {
    if (selectedIds.length === 0) return;
    try {
      const res = await api.bulkStatus(selectedIds, bulkStatus);
      notify(`Updated ${res.updated} job(s) to ${bulkStatus}.`);
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Bulk update failed', true);
    }
  };

  const geminiProgressBanner = (verifyRunning || gTask.status === 'completed' || gTask.status === 'cancelled' || gTask.status === 'failed') && (
    <div
      className="card"
      style={{
        padding: '8px 12px',
        marginBottom: 8,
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
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12, marginBottom: verifyRunning ? 5 : 0, flexWrap: 'wrap' }}>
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
            <button type="button" className="btn btn-sm" onClick={() => sync.cancelGeminiVerify()} style={{ color: 'var(--danger)', height: 26 }}>
              <Square size={11} /> Stop
            </button>
          ) : (
            <>
              {unvCount > 0 && (
                <button type="button" className="btn btn-sm btn-primary" onClick={() => sync.startVerifyAi(0)} style={{ height: 26 }}>
                  <Sparkles size={11} /> Resume ({unvCount})
                </button>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => sync.clearGeminiLogs()}
                aria-label="Dismiss Gemini status"
                style={{ padding: '2px 6px', height: 26 }}
              >
                <X size={13} />
              </button>
            </>
          )}
        </div>
      </div>
      {verifyRunning && (
        <div style={{ width: '100%', height: 5, background: 'var(--surface)', borderRadius: 999, overflow: 'hidden' }}>
          <div style={{ width: `${verifyPct}%`, height: '100%', background: 'var(--primary)', borderRadius: 999, transition: 'width 0.3s ease' }} />
        </div>
      )}
    </div>
  );

  const filterDrawer = showFilters && (
    <div className="filter-panel" role="region" aria-label="Advanced job filters" style={{ marginBottom: 8 }}>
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
          <select id="flt-sort" value={sortBy} onChange={(e) => onSortByChange(e.target.value)}>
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
          <label className={`toggle-chip ${comp25Only ? 'active' : ''}`} style={{ height: 30 }}>
            <input type="checkbox" checked={comp25Only} onChange={(e) => setComp25Only(e.target.checked)} />
            Est. ≥₹25L
          </label>
          <label className={`toggle-chip ${fullJdOnly ? 'active' : ''}`} style={{ height: 30 }}>
            <input type="checkbox" checked={fullJdOnly} onChange={(e) => setFullJdOnly(e.target.checked)} />
            Full JD only
          </label>
          <button
            type="button"
            className="btn btn-sm"
            style={{ height: 30, whiteSpace: 'nowrap' }}
            disabled={checkingLiveness}
            title="Check up to 30 older (>14d) or undated active jobs via official APIs / soft-404 check (respects board blocks & cooldowns)"
            onClick={async () => {
              setCheckingLiveness(true);
              try {
                const r = await api.recheckLiveness(30, 14);
                notify(`Liveness check: ${r.checked} checked, ${r.still_live} live, ${r.marked_closed} closed (${r.deactivated} deactivated, ${r.skipped_cooldown} cooldown).`);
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
          {activeExtraFilterCount > 0 && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={resetExtraFilters}>
              <X size={13} /> Reset filters
            </button>
          )}
          <button type="button" className="btn btn-sm" onClick={() => setShowFilters(false)}>
            Done
          </button>
        </div>
      </div>
    </div>
  );

  const sharedToolbar = (
    <div className="rd-split-toolbar">
      {/* Row 1: Quick filter pills + closed hint + Verify All */}
      <div className="quick-pills jobs-pills" style={{ marginBottom: 6 }}>
        {pills.map((p) => (
          <button
            key={p.id}
            type="button"
            className={`pill-btn ${quickFilter === p.id ? 'active' : ''}`}
            onClick={() => onQuickFilterChange(p.id)}
          >
            {p.label}
          </button>
        ))}
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          {hiddenClosedCount > 0 && (
            <span
              className="muted tabular"
              style={{ fontSize: 11.5, whiteSpace: 'nowrap' }}
              title={`Switch to All / clear Best Chance sort or select Status = Rejected in Filters (${hiddenRejected} rejected/withdrawn/ghosted, ${hiddenSkipped} skipped)`}
            >
              {hiddenRejected > 0 ? `${hiddenClosedCount} rejected/closed hidden` : `${hiddenClosedCount} closed hidden`}
            </span>
          )}
          {geminiMeta?.configured && (
            verifyRunning ? (
              <button type="button" className="btn btn-sm" onClick={() => sync.cancelGeminiVerify()} style={{ color: 'var(--danger)', whiteSpace: 'nowrap', height: 30 }}>
                <Square size={11} /> Stop Gemini ({gTask.done}/{gTask.total || '?'})
              </button>
            ) : (
              <button
                type="button"
                className={`btn btn-sm ${unvCount > 0 ? 'btn-primary' : ''}`}
                disabled={unvCount === 0}
                onClick={() => sync.startVerifyAi(0)}
                style={{ whiteSpace: 'nowrap', height: 30 }}
                title={
                  unvCount > 0
                    ? `Verifies all listed jobs with a full JD (>=300 chars) safely at <=${geminiMeta.rpm_cap} RPM (~${geminiMeta.est_minutes_remaining}m). Thin alerts without a resolved JD are skipped.`
                    : 'All listed non-service jobs with a full JD (>=300 chars) are verified by Gemini.'
                }
              >
                <Sparkles size={12} /> {unvCount > 0 ? `Verify All (${unvCount})` : 'All AI Verified'}
              </button>
            )
          )}
        </div>
      </div>

      {/* Row 2: Search, Hide AI Mismatch, Max 3/co, Sort, Sources, Filters, CSV, Split|Table */}
      <div className="toolbar jobs-toolbar" style={{ marginBottom: 0 }}>
        <input
          type="search"
          placeholder="Search title, company…"
          style={{ minWidth: 195 }}
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        <label
          className={`toggle-chip ${hideAiMismatch ? 'active' : ''} ${aiVerdictFilter ? 'disabled' : ''}`}
          title="Hide postings Gemini flagged as Mismatch (Go Track pill always keeps Go roles visible)"
        >
          <input
            type="checkbox"
            checked={hideAiMismatch}
            disabled={Boolean(aiVerdictFilter)}
            onChange={(e) => onHideAiMismatchChange(e.target.checked)}
          />
          <span>Hide AI Mismatch</span>
          <span className="tabular" style={{ opacity: 0.78 }}>({mismatchCount})</span>
        </label>
        <label
          className={`toggle-chip ${capPerCompany ? 'active' : ''}`}
          title="Show top 3 roles per company inline with a Show all expander (stops large companies from flooding the queue)"
        >
          <input
            type="checkbox"
            checked={capPerCompany}
            onChange={(e) => setCapPerCompany(e.target.checked)}
          />
          <span>Max 3/co</span>
        </label>
        <select value={sortBy} onChange={(e) => onSortByChange(e.target.value)} aria-label="Sort jobs" style={{ width: 'auto', whiteSpace: 'nowrap' }}>
          <option value="acceptability_desc">Best Chance</option>
          <option value="score_desc">Highest Match</option>
          <option value="updated_desc">Recently Updated</option>
          <option value="discovered_desc">Newest Discovered</option>
          <option value="company_asc">Company A–Z</option>
        </select>
        <div ref={sourcePopoverRef} style={{ position: 'relative' }}>
          <button
            type="button"
            className="btn btn-sm"
            aria-expanded={showSourcePopover}
            aria-haspopup="dialog"
            onClick={() => setShowSourcePopover((v) => !v)}
            style={{
              height: 'var(--control-h)',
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
            <ChevronDown size={13} />
          </button>
          {showSourcePopover && (
            <div
              className="card"
              role="dialog"
              aria-label="Filter by sources"
              style={{
                position: 'absolute',
                top: 'calc(100% + 6px)',
                left: 0,
                zIndex: 40,
                width: 310,
                maxHeight: 420,
                overflowY: 'auto',
                padding: '10px 12px',
                boxShadow: '0 10px 28px rgba(0,0,0,0.18)',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong style={{ fontSize: 12.5 }}>Filter by Source</strong>
                <div style={{ display: 'flex', gap: 6 }}>
                  {selectedSources.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      style={{ padding: '2px 6px', fontSize: 11.5 }}
                      onClick={() => onSelectedSourcesChange([])}
                    >
                      Clear all
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ padding: '2px 6px', fontSize: 11.5 }}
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
                              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{f.label}</span>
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
            height: 'var(--control-h)',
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
          <SlidersHorizontal size={14} />
          Filters{activeExtraFilterCount > 0 ? ` (${activeExtraFilterCount})` : ''}
        </button>
        <a href="/api/jobs/export/csv" className="btn btn-sm" style={{ height: 'var(--control-h)', whiteSpace: 'nowrap' }}>
          <Download size={14} /> CSV
        </a>
        <div className="segmented" style={{ marginLeft: 'auto', flexShrink: 0 }}>
          <button type="button" className={activeView === 'split' ? 'active' : ''} onClick={() => setView('split')}>
            <Columns2 size={14} /> Split
          </button>
          <button type="button" className={activeView === 'table' ? 'active' : ''} onClick={() => setView('table')}>
            <List size={14} /> Table
          </button>
        </div>
      </div>
    </div>
  );

  const handleRequestAppliedFallback = useCallback((job: Job) => {
    if (onRequestMarkApplied) onRequestMarkApplied(job);
    else handleMoveStatus(job.id, 'applied');
  }, [onRequestMarkApplied, handleMoveStatus]);

  if (activeView === 'split') {
    return (
      <div className="rd-split-shell">
        {sharedToolbar}
        {geminiProgressBanner}
        {filterDrawer}

        <div className="rd-split-panes">
          {/* Left Queue Pane */}
          <div className="rd-split-list" role="region" aria-label="Job queue">
            {tableRows.length === 0 ? (
              <div className="rd-empty" style={{ padding: '28px 16px' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
                <div className="muted" style={{ fontSize: 12.5 }}>Try switching to &ldquo;All&rdquo;, unchecking &ldquo;Hide AI Mismatch&rdquo;, or resetting filters.</div>
              </div>
            ) : (
              <>
                <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
                  {pagedRows.map((job) => {
                    const isActive = job.id === activeSelectedJobId;
                    const acc = job.match_details?.acceptance_score ?? job.match_score;
                    const scoreStyle = acc >= 75
                      ? { background: 'var(--success-soft)', color: 'var(--success)' }
                      : acc >= 55
                        ? { background: 'var(--warning-soft)', color: 'var(--warning)' }
                        : { background: 'var(--danger-soft)', color: 'var(--danger)' };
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
                          className={`rd-split-row${isActive ? ' active' : ''}`}
                          onClick={() => setSelectedJobId(job.id)}
                          style={{
                            width: '100%',
                            display: 'grid',
                            gridTemplateColumns: '44px minmax(0, 1fr) auto',
                            alignItems: 'center',
                            gap: 10,
                            textAlign: 'left',
                            padding: '10px 12px',
                            border: 'none',
                            borderBottom: '1px solid var(--border)',
                            background: isActive ? 'var(--primary-soft)' : 'transparent',
                            color: 'inherit',
                            cursor: 'pointer',
                          }}
                        >
                          {/* Signal 1: Tabular acceptance score */}
                          <span
                            className="rd-split-score tabular"
                            style={{
                              ...scoreStyle,
                              fontWeight: 700,
                              fontSize: 12,
                              textAlign: 'center',
                              borderRadius: 8,
                              padding: '4px 0',
                            }}
                          >
                            {acc}
                          </span>

                          {/* Signal 2: Title + Company (+ optional short location/mode hint) */}
                          <span style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 2 }}>
                            <span
                              style={{
                                fontSize: 13,
                                fontWeight: isActive ? 700 : 600,
                                color: 'var(--text)',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                              title={job.title}
                            >
                              {job.title}
                            </span>
                            <span
                              style={{
                                fontSize: 12,
                                color: 'var(--text-muted)',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                            >
                              {job.company_name}
                              {locHint ? ` · ${locHint}` : ''}
                            </span>
                          </span>

                          {/* Signal 3: Single highest-signal pill */}
                          {signal ? (
                            <span
                              className="rd-split-signal"
                              style={{
                                background: SIGNAL_STYLES[signal.tone].bg,
                                color: SIGNAL_STYLES[signal.tone].color,
                                fontSize: 10.5,
                                fontWeight: 600,
                                padding: '2px 7px',
                                borderRadius: 999,
                                whiteSpace: 'nowrap',
                              }}
                            >
                              {signal.label}
                            </span>
                          ) : (
                            <span />
                          )}
                        </button>

                        {expander && (
                          <div
                            style={{
                              padding: '5px 12px',
                              borderBottom: '1px solid var(--border)',
                              background: 'var(--surface-alt)',
                            }}
                          >
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              style={{ fontSize: 11.5, padding: '1px 6px', height: 24, color: 'var(--primary)' }}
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

                {/* Pagination + Keyboard Hint Footer */}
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
                    <span className="muted tabular" title={`${tableRows.length} shown${tableRows.length < visibleJobs.length ? ` (${visibleJobs.length - tableRows.length} collapsed by Max 3/co)` : ''}`}>
                      Page {safePage}/{totalPages} · {tableRows.length}
                    </span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                      <select
                        value={pageSize}
                        onChange={(e) => setPageSize(Number(e.target.value))}
                        aria-label="Rows per page"
                        style={{ width: 'auto', minWidth: 64, height: 26, fontSize: 11, padding: '0 22px 0 7px' }}
                      >
                        <option value={25}>25</option>
                        <option value={50}>50</option>
                        <option value={100}>100</option>
                      </select>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 26, padding: '0 8px', fontSize: 11.5 }}
                        disabled={safePage <= 1}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                      >
                        Prev
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 26, padding: '0 8px', fontSize: 11.5 }}
                        disabled={safePage >= totalPages}
                        onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                      >
                        Next
                      </button>
                    </div>
                  </div>
                  <div className="rd-kbd-hint">
                    J/K move · S shortlist · X skip · A applied · R referral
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

  return (
    <div>
      {sharedToolbar}
      {geminiProgressBanner}
      {filterDrawer}

      {selectedIds.length > 0 && (
        <div className="card" style={{ marginBottom: 12, padding: '10px 14px', display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ fontWeight: 600 }}>{selectedIds.length} selected</span>
          <select value={bulkStatus} onChange={(e) => setBulkStatus(e.target.value as JobStatus)}>
            {JOB_STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <button type="button" className="btn btn-primary btn-sm" onClick={handleBulkApply}>Apply Status</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSelectedIds([])}>Clear</button>
        </div>
      )}

      {visibleJobs.length === 0 ? (
        <div className="card empty-state">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
          <div className="muted">Try switching to &ldquo;All&rdquo;, unchecking &ldquo;Hide AI Mismatch&rdquo;, or resetting filters.</div>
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
            onMoveStatus={handleMoveStatus}
            onRequestMarkApplied={onRequestMarkApplied}
            companyExpanderAfter={companyExpanderAfter}
            onExpandCompany={handleExpandCompany}
          />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginTop: 10, fontSize: 12.5 }}>
            <span className="muted tabular">
              Showing {tableRows.length === 0 ? 0 : (safePage - 1) * pageSize + 1}–{Math.min(safePage * pageSize, tableRows.length)} of {tableRows.length}
              {tableRows.length < visibleJobs.length ? ` (${visibleJobs.length - tableRows.length} collapsed by Max 3/co)` : ''}
              {' '}· Page {safePage} of {totalPages}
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
              <button type="button" className="btn btn-sm" disabled={safePage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>← Prev</button>
              <button type="button" className="btn btn-sm" disabled={safePage >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>Next →</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
