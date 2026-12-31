import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import { useJobFilters } from '../hooks/useJobFilters';
import { usePipelineKeyboard } from '../hooks/usePipelineKeyboard';
import type {
  Contact,
  Job,
  JobStatus,
  ResumeVariant,
  SkipReason,
  SourceFacet,
} from '../types';
import { formatAge, getIstDateInputPlusDays } from '../utils/dates';
import { getScoreBadgeStyle, getStatusMeta } from '../utils/jobMeta';
import {
  type QuickFilter,
  MIN_FULL_JD_CHARS,
  getJobJdLength,
  isAiMatch,
  isGoTrackJob,
  isVisibleAiMismatch,
} from '../utils/jobFilters';
import type { AppliedCaptureDefaults } from '../components/AppliedCaptureModal';
import { JobsTable } from '../components/JobsTable';
import { PipelineReadingPane } from '../components/PipelineReadingPane';
import { BulkActionBar } from '../components/pipeline/BulkActionBar';
import { GeminiProgressBanner } from '../components/pipeline/GeminiProgressBanner';
import { PipelineFilterDrawer } from '../components/pipeline/PipelineFilterDrawer';
import { PipelineToolbar } from '../components/pipeline/PipelineToolbar';
import { SkipReasonStrip, type SkipReasonChip } from '../components/pipeline/SkipReasonStrip';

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
  sourcesLoading?: boolean;
  sortBy: string;
  onSortByChange: (v: string) => void;
  view?: JobsViewMode;
  onViewChange?: (v: JobsViewMode) => void;
  quickFilter: QuickFilter;
  onQuickFilterChange: (v: QuickFilter) => void;
  hideAiMismatch: boolean;
  onHideAiMismatchChange: (v: boolean) => void;
  detailVersion?: number;
  inertReadingPane?: boolean;
  onOpenJob: (jobId: number, queueIds?: number[]) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
  selectedJobId?: number | null;
  onSelectedJobIdChange?: (id: number | null) => void;
  resumes?: ResumeVariant[];
  contacts?: Contact[];
  onRequestMarkApplied?: (job: Job, defaults?: AppliedCaptureDefaults) => void;
}

function getSplitSignal(
  job: Job,
): { label: string; tone: 'success' | 'info' | 'warning' | 'danger' | 'primary' | 'muted' } | null {
  if (job.status === 'offer') return { label: 'Offer', tone: 'success' };
  if (job.status === 'interview') return { label: 'Interview', tone: 'success' };
  if (job.status === 'screening') return { label: 'Screening', tone: 'primary' };
  if (job.status === 'assessment') return { label: 'Assessment', tone: 'info' };
  if (job.status === 'applied') return { label: 'Applied', tone: 'primary' };
  if (job.status === 'referral_requested') return { label: 'Asked Ref', tone: 'info' };
  if (job.status === 'shortlisted') return { label: 'Shortlist', tone: 'warning' };
  if (job.status === 'tailored') return { label: 'Tailored', tone: 'primary' };
  if (isGoTrackJob(job)) return { label: 'Go', tone: 'info' };
  if (getJobJdLength(job) < MIN_FULL_JD_CHARS) return { label: 'Needs JD', tone: 'warning' };
  if (isAiMatch(job)) return { label: 'AI ✓', tone: 'success' };
  if (isVisibleAiMismatch(job)) return { label: 'Mismatch', tone: 'danger' };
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
  sourcesLoading = false,
  sortBy,
  onSortByChange,
  view,
  onViewChange,
  quickFilter,
  onQuickFilterChange,
  hideAiMismatch,
  onHideAiMismatchChange,
  detailVersion = 0,
  inertReadingPane = false,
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
  const [bulkFollowUpDate, setBulkFollowUpDate] = useState<string>(() => getIstDateInputPlusDays(5));
  const [bulkBusy, setBulkBusy] = useState(false);

  const [showFilters, setShowFilters] = useState(false);
  const [checkingLiveness, setCheckingLiveness] = useState(false);
  const [showSourcePopover, setShowSourcePopover] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);
  const [mobileShowDetail, setMobileShowDetail] = useState(false);

  const [lastSkipped, setLastSkipped] = useState<{
    id: number;
    title: string;
    company_name: string;
  } | null>(null);
  const [taggingSkip, setTaggingSkip] = useState(false);

  const sourcePopoverRef = useRef<HTMLDivElement>(null);
  const moreMenuRef = useRef<HTMLDivElement>(null);
  const filtersBtnRef = useRef<HTMLButtonElement>(null);
  const rowRefs = useRef<Map<number, HTMLButtonElement>>(new Map());
  const ignoreDialogContainers = useMemo(() => [sourcePopoverRef, moreMenuRef], []);

  const sync = useSync();
  const verifyRunning = sync.geminiRunning;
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

  useEffect(() => {
    if (!lastSkipped) return;
    const t = window.setTimeout(() => setLastSkipped(null), 6000);
    return () => window.clearTimeout(t);
  }, [lastSkipped]);

  const filters = useJobFilters({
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
  });

  const {
    tableRows,
    pagedRows,
    page: safePage,
    setPage,
    pageSize,
    setPageSize,
    totalPages,
    visibleJobs,
    counts,
    companyExpanderAfter,
    handleExpandCompany,
  } = filters;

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

  const pills = useMemo(
    () => [
      {
        id: 'recommended' as QuickFilter,
        label: `Recommended (${counts.recommended})`,
        title: 'Full JD (≥300 chars), fit ≥35, verified GCC/Product, no hard mismatch',
      },
      {
        id: 'top' as QuickFilter,
        label: `Strong ≥70% (${counts.top})`,
        title: 'Chance ≥70%, verified GCC/Product',
      },
      {
        id: 'referral_requested' as QuickFilter,
        label: `Asked Ref (${counts.referral_requested})`,
        title: 'Roles waiting on a referral reply',
        secondary: counts.referral_requested === 0,
      },
      {
        id: 'needs_jd' as QuickFilter,
        label: `Needs JD (${counts.needs_jd})`,
        title: 'Short listings (<300 chars) waiting for full JD fetch or paste',
        secondary: true,
      },
      {
        id: 'go' as QuickFilter,
        label: `Go Track (${counts.go})`,
        title: 'Strictly Go/Golang-language roles (excludes generic AI mismatches)',
        secondary: true,
      },
      {
        id: 'pipeline' as QuickFilter,
        label: `Tracked (${counts.pipeline})`,
        title: 'Active tracked roles (shortlisted, tailored, applied, assessment, screening, interview, offer)',
      },
      { id: 'all' as QuickFilter, label: `All (${counts.all})` },
    ],
    [counts],
  );

  useEffect(() => {
    const visibleSet = new Set(visibleJobs.map((j) => j.id));
    setSelectedIds((prev) => {
      const next = prev.filter((id) => visibleSet.has(id));
      return next.length === prev.length ? prev : next;
    });
  }, [visibleJobs]);

  const tableRowsRef = useRef<Job[]>([]);
  const pagedRowsRef = useRef<Job[]>([]);
  const lastActiveIndexRef = useRef<number>(-1);
  const jobsById = useMemo(() => {
    const map = new Map<number, Job>();
    for (const j of jobs) map.set(j.id, j);
    return map;
  }, [jobs]);
  const jobsByIdRef = useRef<Map<number, Job>>(jobsById);

  useEffect(() => {
    tableRowsRef.current = tableRows;
    if (activeSelectedJobId !== null) {
      const foundIdx = tableRows.findIndex((j) => j.id === activeSelectedJobId);
      if (foundIdx >= 0) lastActiveIndexRef.current = foundIdx;
    }
  }, [tableRows, activeSelectedJobId]);

  useEffect(() => {
    pagedRowsRef.current = pagedRows;
  }, [pagedRows]);

  useEffect(() => {
    jobsByIdRef.current = jobsById;
  }, [jobsById]);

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
          setLastSkipped((curr) => (curr && curr.id === jobId ? null : curr));
          notify(`Moved to ${getStatusMeta(status).label}.`);
        }
        onRefresh();
      } catch (err) {
        notify(err instanceof Error ? err.message : 'Status update failed', true);
        throw err;
      }
    },
    [notify, onRefresh],
  );

  const handleMoveStatusTable = useCallback(
    (jobId: number, status: JobStatus) => {
      void handleMoveStatus(jobId, status).catch(() => {});
    },
    [handleMoveStatus],
  );

  const handleTagSkipReason = useCallback(
    async (reason: SkipReason, chip?: SkipReasonChip) => {
      if (!lastSkipped || taggingSkip) return;
      setTaggingSkip(true);
      try {
        await api.updateJob(lastSkipped.id, { status: 'skipped', skip_reason: reason });
        if (chip?.timelineNote) {
          try {
            await api.addTimelineEvent(lastSkipped.id, 'note', chip.timelineNote);
          } catch {
            // non-blocking
          }
        }
        const label = chip?.label || reason;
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
    [pageSize, safePage, setPage, setSelectedJobId],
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
    [activeSelectedJobId, pageSize, safePage, setPage, setSelectedJobId],
  );

  usePipelineKeyboard({
    active: activeView === 'split',
    suspended: showSourcePopover || showMoreMenu,
    activeJob,
    onMoveSelectionBy: handleMoveSelectionBy,
    onQuickStatus: handleQuickStatus,
    onAdvanceFrom: handleAdvanceFrom,
    onRequestMarkApplied,
    onMoveStatus: handleMoveStatus,
    ignoreContainers: ignoreDialogContainers,
  });

  const handleToggleSelect = useCallback((id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);

  const handleToggleSelectAll = useCallback(() => {
    setSelectedIds((prev) => {
      const pageIds = pagedRowsRef.current.map((j) => j.id);
      const pageSet = new Set(pageIds);
      const allIn = pageIds.length > 0 && pageIds.every((id) => prev.includes(id));
      return allIn ? prev.filter((id) => !pageSet.has(id)) : Array.from(new Set([...prev, ...pageIds]));
    });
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

  const handleBulkApply = useCallback(async () => {
    if (selectedIds.length === 0 || bulkBusy) return;
    setBulkBusy(true);
    try {
      if (bulkStatus === 'applied') {
        const res = await api.bulkApplyJobs({
          job_ids: selectedIds,
          resume_id: bulkResumeId === '' ? null : Number(bulkResumeId),
          follow_up_date: bulkFollowUpDate || null,
          notes: '',
        });
        const failCount = res.failed?.length ?? 0;
        const skipCount = res.skipped?.length ?? 0;
        if (failCount > 0) {
          notify(`Marked ${res.updated} applied (${failCount} failed${skipCount ? `, ${skipCount} skipped` : ''}).`, true);
        } else {
          notify(
            `Marked ${res.updated} job(s) applied${bulkFollowUpDate ? ` with follow-up ${bulkFollowUpDate}` : ''}${skipCount ? ` (${skipCount} skipped)` : ''}.`,
          );
        }
      } else {
        const res = await api.bulkStatus(selectedIds, bulkStatus);
        notify(`Updated ${res.updated} job(s) to ${getStatusMeta(bulkStatus).label}.`);
      }
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Bulk update failed', true);
    } finally {
      setBulkBusy(false);
    }
  }, [selectedIds, bulkBusy, bulkStatus, bulkResumeId, bulkFollowUpDate, notify, onRefresh]);

  const handleRecheckLiveness = useCallback(async () => {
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
  }, [notify, onRefresh]);

  const handleRequestAppliedFallback = useCallback(
    (job: Job, defaults?: AppliedCaptureDefaults) => {
      if (onRequestMarkApplied) onRequestMarkApplied(job, defaults);
      else void handleMoveStatus(job.id, 'applied').catch(() => {});
    },
    [onRequestMarkApplied, handleMoveStatus],
  );

  const sharedToolbar = (
    <PipelineToolbar
      pills={pills}
      quickFilter={quickFilter}
      onQuickFilterChange={onQuickFilterChange}
      directAtsCount={counts.direct_ats}
      stretchCount={counts.stretch}
      hiddenApplied={filters.hiddenApplied}
      hiddenClosedCount={filters.hiddenClosedCount}
      hiddenRejected={filters.hiddenRejected}
      hiddenSkipped={filters.hiddenSkipped}
      hiddenListingClosed={filters.hiddenListingClosed}
      geminiMeta={geminiMeta}
      search={search}
      onSearchChange={onSearchChange}
      directAtsOnly={filters.directAtsOnly}
      onDirectAtsOnlyChange={filters.setDirectAtsOnly}
      hideAiMismatch={hideAiMismatch}
      onHideAiMismatchChange={onHideAiMismatchChange}
      mismatchCount={filters.mismatchCount}
      aiVerdictFilterActive={Boolean(filters.aiVerdictFilter)}
      sortBy={sortBy}
      onSortByChange={onSortByChange}
      sourceFacets={sourceFacets}
      sourcesLoading={sourcesLoading}
      selectedSources={selectedSources}
      onSelectedSourcesChange={onSelectedSourcesChange}
      showSourcePopover={showSourcePopover}
      onShowSourcePopoverChange={setShowSourcePopover}
      sourcePopoverRef={sourcePopoverRef}
      showFilters={showFilters}
      onToggleFilters={() => setShowFilters((s) => !s)}
      filtersBtnRef={filtersBtnRef}
      activeExtraFilterCount={filters.activeExtraFilterCount}
      showMoreMenu={showMoreMenu}
      onShowMoreMenuChange={setShowMoreMenu}
      moreMenuRef={moreMenuRef}
      activeView={activeView}
      onViewChange={setView}
    />
  );

  const skipReasonStrip = lastSkipped && (
    <SkipReasonStrip
      companyName={lastSkipped.company_name}
      busy={taggingSkip}
      onTag={(reason, chip) => void handleTagSkipReason(reason, chip)}
      onUndo={() => void handleUndoSkip()}
      onDismiss={() => setLastSkipped(null)}
    />
  );

  const handleResetAllFilters = useCallback(() => {
    filters.resetExtraFilters();
    onSearchChange('');
    onQuickFilterChange('all');
  }, [filters, onSearchChange, onQuickFilterChange]);

  const filterDrawer = showFilters && (
    <PipelineFilterDrawer
      tierFilter={filters.tierFilter}
      onTierFilterChange={filters.setTierFilter}
      aiVerdictFilter={filters.aiVerdictFilter}
      onAiVerdictFilterChange={filters.setAiVerdictFilter}
      workModeFilter={filters.workModeFilter}
      onWorkModeFilterChange={filters.setWorkModeFilter}
      freshnessFilter={filters.freshnessFilter}
      onFreshnessFilterChange={filters.setFreshnessFilter}
      atsFilter={atsFilter}
      onAtsFilterChange={onAtsFilterChange}
      statusFilter={statusFilter}
      onStatusFilterChange={onStatusFilterChange}
      sortBy={sortBy}
      onSortByChange={onSortByChange}
      stretch6yOnly={filters.stretch6yOnly}
      onStretch6yOnlyChange={filters.setStretch6yOnly}
      stretchCount={counts.stretch}
      comp25Only={filters.comp25Only}
      onComp25OnlyChange={filters.setComp25Only}
      fullJdOnly={filters.fullJdOnly}
      onFullJdOnlyChange={filters.setFullJdOnly}
      capPerCompany={filters.capPerCompany}
      onCapPerCompanyChange={filters.setCapPerCompany}
      capActive={filters.capActive}
      collapsedByCompany={filters.collapsedByCompany}
      checkingLiveness={checkingLiveness}
      onRecheckLiveness={() => void handleRecheckLiveness()}
      visibleCount={visibleJobs.length}
      totalCount={jobs.length}
      hasActiveFilters={filters.activeExtraFilterCount > 0 || filters.directAtsOnly || filters.hideEvergreen60}
      onReset={filters.resetExtraFilters}
      onClose={() => setShowFilters(false)}
      triggerRef={filtersBtnRef}
    />
  );

  if (activeView === 'split') {
    return (
      <div className="rd-split-shell">
        {sharedToolbar}
        {skipReasonStrip}
        <GeminiProgressBanner unverifiedCount={geminiMeta?.unverified_eligible_count ?? 0} />
        {filterDrawer}

        <div className={`rd-split-panes${mobileShowDetail && activeSelectedJobId !== null ? ' mobile-show-detail' : ''}`}>
          <div className="rd-split-list" role="region" aria-label="Job queue">
            {loading && jobs.length === 0 ? (
              <div className="rd-empty" style={{ padding: '28px 16px' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>Loading pipeline…</div>
                <div className="muted" style={{ fontSize: 12.5 }}>Fetching active roles and rankings.</div>
              </div>
            ) : tableRows.length === 0 ? (
              <div className="rd-empty" style={{ padding: '28px 16px' }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
                <div className="muted" style={{ fontSize: 12.5, marginBottom: 10 }}>
                  Try checking &ldquo;Needs JD&rdquo;, switching to &ldquo;All&rdquo;, or resetting filters.
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'center' }}>
                  <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} onClick={handleResetAllFilters}>
                    Reset Filters
                  </button>
                  <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => onQuickFilterChange('needs_jd')}>
                    Needs JD
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
                  {pagedRows.map((job) => {
                    const isSelected = job.id === activeSelectedJobId;
                    const md = job.match_details;
                    const av = md?.ai_verdict;
                    const chance = md?.acceptance_score ?? job.match_score;
                    const scoreStyle = getScoreBadgeStyle(chance, md?.blocked);
                    const scoreTooltip = [
                      `Chance: ${chance}%`,
                      `Fit: ${job.match_score}%`,
                      av ? `AI: ${av.is_true_match ? 'Match' : 'Mismatch'} (${av.fit_score}%)` : '',
                      `Age: ${formatAge(job.date_posted || job.discovered_at) || '—'}`,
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
                          onClick={() => {
                            setSelectedJobId(job.id);
                            setMobileShowDetail(true);
                          }}
                        >
                          <span
                            className="rd-split-score tabular"
                            title={scoreTooltip}
                            style={scoreStyle}
                          >
                            {md?.blocked ? '—' : `${chance}%`}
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
                                fontSize: 'var(--text-xs)',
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
                      title={`${tableRows.length} shown${tableRows.length < visibleJobs.length ? ` (${visibleJobs.length - tableRows.length} collapsed by Cap 3 / co)` : ''}`}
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
                  <div className="rd-kbd-hint" aria-label="Keyboard shortcuts" style={{ flexWrap: 'wrap', gap: 6 }}>
                    <span><kbd className="rd-kbd">j</kbd>/<kbd className="rd-kbd">k</kbd> Move</span>
                    <span><kbd className="rd-kbd">s</kbd> Shortlist</span>
                    <span><kbd className="rd-kbd">x</kbd> Skip</span>
                    <span><kbd className="rd-kbd">a</kbd> Apply</span>
                    <span><kbd className="rd-kbd">r</kbd> Referral</span>
                  </div>
                </div>
              </>
            )}
          </div>

          <div className="rd-split-detail">
            <PipelineReadingPane
              jobId={activeSelectedJobId}
              summaryJob={activeJob}
              detailVersion={detailVersion}
              inertBackground={inertReadingPane}
              resumes={resumes}
              contacts={contacts}
              onOpenFullDrawer={handleOpenJobWithQueue}
              onRequestMarkApplied={handleRequestAppliedFallback}
              onQuickStatus={handleQuickStatus}
              onAdvanceNext={() => handleAdvanceFrom(activeSelectedJobId)}
              onBackToQueue={() => setMobileShowDetail(false)}
              onChanged={onRefresh}
              notify={notify}
            />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="rd-table-shell">
      {sharedToolbar}
      {skipReasonStrip}
      <GeminiProgressBanner unverifiedCount={geminiMeta?.unverified_eligible_count ?? 0} />
      {filterDrawer}

      <BulkActionBar
        selectedCount={selectedIds.length}
        bulkStatus={bulkStatus}
        onBulkStatusChange={setBulkStatus}
        bulkResumeId={bulkResumeId}
        onBulkResumeIdChange={setBulkResumeId}
        bulkFollowUpDate={bulkFollowUpDate}
        onBulkFollowUpDateChange={setBulkFollowUpDate}
        resumes={resumes}
        busy={bulkBusy}
        onApply={handleBulkApply}
        onClear={() => setSelectedIds([])}
      />

      {loading && jobs.length === 0 ? (
        <div className="card empty-state">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Loading pipeline…</div>
          <div className="muted">Fetching active roles, match scores, and source facets.</div>
        </div>
      ) : visibleJobs.length === 0 ? (
        <div className="card empty-state">
          <div style={{ fontWeight: 600, marginBottom: 4 }}>No jobs match your filters</div>
          <div className="muted" style={{ marginBottom: 12 }}>
            Try checking &ldquo;Needs JD&rdquo;, switching to &ldquo;All&rdquo;, or resetting filters.
          </div>
          <div style={{ display: 'inline-flex', gap: 8, flexWrap: 'wrap', justifyContent: 'center' }}>
            <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} onClick={handleResetAllFilters}>
              Reset Filters
            </button>
            <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => onQuickFilterChange('needs_jd')}>
              Needs JD
            </button>
          </div>
        </div>
      ) : (
        <>
          <JobsTable
            jobs={pagedRows}
            selectedIds={selectedIds}
            onToggleSelect={handleToggleSelect}
            onToggleSelectAll={handleToggleSelectAll}
            onOpenJob={handleOpenJobWithQueue}
            onMoveStatus={handleMoveStatusTable}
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
                ? ` (${visibleJobs.length - tableRows.length} collapsed by Cap 3 / co)`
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
