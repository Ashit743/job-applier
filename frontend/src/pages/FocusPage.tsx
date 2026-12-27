import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, ArrowUpRight, Plus, RefreshCw, Sparkles, X } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import type { AnalyticsData, DueFollowUpItem, Job } from '../types';
import { safeHttpUrl } from '../utils/urls';
import { formatAge, formatShortDate } from '../utils/dates';
import { getScoreBadgeStyle, getStatusMeta } from '../utils/jobMeta';
import {
  type QuickFilter,
  MIN_FULL_JD_CHARS,
  getJobJdLength,
  hasHardMismatch,
  isAiMatch,
  isAiMismatch,
  isClosedOutcome,
  isGoTrackJob,
  isInPipeline,
  isVerifiedTier,
} from '../utils/jobFilters';

export type FocusQuickFilter = QuickFilter;

interface Props {
  jobs: Job[];
  analytics: AnalyticsData | null;
  loading?: boolean;
  companiesCount: number;
  enterprisePortalCount?: number;
  onOpenPipelineJob: (job: Job) => void;
  onNavigatePipeline: (pill?: FocusQuickFilter) => void;
  onNavigateApplications: () => void;
  onNavigateSettings: () => void;
  onRequestMarkApplied: (job: Job) => void;
  onLoadDemo: () => void;
  onAddJob: () => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

const MAX_PER_COMPANY = 2;
const MAX_FOCUS_ROLES = 5;
const MAX_DUE_PREVIEW = 4;
const STRONG_SCORE_THRESHOLD = 70;
const FOLLOW_UP_SNOOZE_DAYS = 5;
const SEVEN_DAYS_MS = 7 * 24 * 60 * 60 * 1000;

const WORK_MODE_LABEL: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'Onsite',
};

type FollowUpUrgency = 'overdue' | 'applied_7d' | 'upcoming';

function cssVar(token: string): string {
  return token.startsWith('var(') ? token : `var(${token})`;
}

function getEffectiveChance(job: Job): number {
  return job.match_details?.acceptance_score ?? job.match_score ?? 0;
}

function getDateValue(job: Job): number {
  const ref = job.date_posted || job.discovered_at;
  if (!ref) return 0;
  const ts = new Date(ref).getTime();
  return Number.isNaN(ts) ? 0 : ts;
}

function classifyFollowUp(job: DueFollowUpItem, nowMs: number): FollowUpUrgency {
  if (job.is_overdue === true) return 'overdue';
  if (job.follow_up_at) {
    const dueTs = new Date(job.follow_up_at).getTime();
    if (!Number.isNaN(dueTs) && dueTs <= nowMs) return 'overdue';
    return 'upcoming';
  }
  if (job.applied_at) {
    const appTs = new Date(job.applied_at).getTime();
    if (!Number.isNaN(appTs) && nowMs - appTs >= SEVEN_DAYS_MS) return 'applied_7d';
  }
  return 'upcoming';
}

function followUpSortRank(urgency: FollowUpUrgency): number {
  if (urgency === 'overdue') return 0;
  if (urgency === 'applied_7d') return 1;
  return 2;
}

function isEligibleUnreviewed(job: Job): boolean {
  return (
    job.status === 'discovered' &&
    !isClosedOutcome(job) &&
    !job.listing_closed &&
    getJobJdLength(job) >= MIN_FULL_JD_CHARS &&
    !isAiMismatch(job) &&
    !isGoTrackJob(job) &&
    !hasHardMismatch(job)
  );
}

function pickDiverseRoles(
  candidates: Job[],
  seedCounts?: Map<string, number>,
  limit = MAX_FOCUS_ROLES,
): Job[] {
  const counts = new Map<string, number>(seedCounts);
  const picked: Job[] = [];
  for (const job of candidates) {
    if (picked.length >= limit) break;
    const key = (job.company_name || '').trim().toLowerCase() || `id:${job.id}`;
    const used = counts.get(key) ?? 0;
    if (used >= MAX_PER_COMPANY) continue;
    counts.set(key, used + 1);
    picked.push(job);
  }
  return picked;
}

function buildRoleMeta(job: Job): string[] {
  const parts: string[] = [];
  if (job.location?.trim()) parts.push(job.location.trim());
  const mode = WORK_MODE_LABEL[job.work_mode];
  if (mode && !job.location?.toLowerCase().includes(mode.toLowerCase())) {
    parts.push(mode);
  }
  if (job.primary_apply_kind === 'direct_ats') {
    parts.push('Direct ATS');
  }
  const age = formatAge(job.date_posted || job.discovered_at);
  if (age) parts.push(age);
  return parts;
}

export function FocusPage({
  jobs,
  analytics,
  loading = false,
  companiesCount,
  enterprisePortalCount = 0,
  onOpenPipelineJob,
  onNavigatePipeline,
  onNavigateApplications,
  onNavigateSettings,
  onRequestMarkApplied,
  onLoadDemo,
  onAddJob,
  onRefresh,
  notify,
}: Props) {
  const sync = useSync();
  const dueSectionRef = useRef<HTMLElement | null>(null);
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const [pendingApplyJob, setPendingApplyJob] = useState<Job | null>(null);
  const [returnPromptJob, setReturnPromptJob] = useState<Job | null>(null);
  const [geminiConfigured, setGeminiConfigured] = useState(false);

  useEffect(() => {
    api
      .getGeminiStatus()
      .then((g) => setGeminiConfigured(Boolean(g.configured)))
      .catch(() => setGeminiConfigured(false));
  }, []);

  // Gently prompt AppliedCaptureModal when user returns after clicking external Apply
  useEffect(() => {
    if (!pendingApplyJob) return;
    const onFocus = () => {
      const stillUnapplied = jobs.find((j) => j.id === pendingApplyJob.id);
      if (stillUnapplied && stillUnapplied.status !== 'applied') {
        setReturnPromptJob(stillUnapplied);
      }
      setPendingApplyJob(null);
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [pendingApplyJob, jobs]);

  const { duePreview, dueTotal, overdueCount, upcomingCount } = useMemo(() => {
    const nowMs = Date.now();
    const rawItems: DueFollowUpItem[] = Array.isArray(analytics?.due_follow_ups_items)
      ? analytics.due_follow_ups_items
      : (analytics?.due_follow_ups ?? []);

    const enriched = rawItems
      .map((item) => ({ item, urgency: classifyFollowUp(item, nowMs) }))
      .sort((a, b) => {
        const rankDiff = followUpSortRank(a.urgency) - followUpSortRank(b.urgency);
        if (rankDiff !== 0) return rankDiff;
        const aRef = a.item.follow_up_at || a.item.applied_at || '';
        const bRef = b.item.follow_up_at || b.item.applied_at || '';
        const aTs = aRef ? new Date(aRef).getTime() : Number.MAX_SAFE_INTEGER;
        const bTs = bRef ? new Date(bRef).getTime() : Number.MAX_SAFE_INTEGER;
        return aTs - bTs;
      });

    const total = analytics?.due_follow_ups_total ?? rawItems.length;
    const computedOverdue = enriched.filter((e) => e.urgency === 'overdue').length;
    const overdue = analytics?.overdue_follow_ups_count ?? computedOverdue;
    const upcoming = analytics?.upcoming_follow_ups_count ?? Math.max(0, total - overdue);

    return {
      duePreview: enriched.slice(0, MAX_DUE_PREVIEW),
      dueTotal: total,
      overdueCount: overdue,
      upcomingCount: upcoming,
    };
  }, [analytics]);

  const { activeCount, strongUnreviewedCount, needsJdCount, worthReviewing, relaxedTierFallback } = useMemo(() => {
    const active = jobs.filter(isInPipeline).length;
    const needsJd = jobs.filter(
      (j) =>
        j.is_active !== false &&
        !isClosedOutcome(j) &&
        !j.listing_closed &&
        j.status === 'discovered' &&
        getJobJdLength(j) < MIN_FULL_JD_CHARS,
    ).length;

    const eligible = jobs
      .filter(isEligibleUnreviewed)
      .sort((a, b) => {
        const scoreDiff = getEffectiveChance(b) - getEffectiveChance(a);
        if (scoreDiff !== 0) return scoreDiff;
        return getDateValue(b) - getDateValue(a);
      });

    const verified = eligible.filter(isVerifiedTier);
    const strongCount = verified.filter((j) => getEffectiveChance(j) >= STRONG_SCORE_THRESHOLD).length;

    let selected = pickDiverseRoles(verified);
    let usedFallback = false;

    if (selected.length < 3) {
      const selectedIds = new Set(selected.map((j) => j.id));
      const seedCounts = new Map<string, number>();
      for (const j of selected) {
        const key = (j.company_name || '').trim().toLowerCase() || `id:${j.id}`;
        seedCounts.set(key, (seedCounts.get(key) ?? 0) + 1);
      }
      const fallbackPool = eligible.filter((j) => !isVerifiedTier(j) && !selectedIds.has(j.id));
      const extra = pickDiverseRoles(fallbackPool, seedCounts, MAX_FOCUS_ROLES - selected.length);
      if (extra.length > 0) {
        selected = [...selected, ...extra];
        usedFallback = true;
      }
    }

    return {
      activeCount: active,
      strongUnreviewedCount: strongCount,
      needsJdCount: needsJd,
      worthReviewing: selected,
      relaxedTierFallback: usedFallback,
    };
  }, [jobs]);

  const handleFollowUpAction = async (
    job: Job,
    action: 'followed_up' | 'heard_back' | 'rejected',
  ) => {
    if (busyJobId === job.id) return;
    setBusyJobId(job.id);
    try {
      if (action === 'followed_up') {
        const nextFollowUp = new Date(
          Date.now() + FOLLOW_UP_SNOOZE_DAYS * 24 * 60 * 60 * 1000,
        ).toISOString();
        await api.updateJob(job.id, { follow_up_at: nextFollowUp });
        try {
          await api.addTimelineEvent(job.id, 'follow_up', 'Marked followed up from Focus');
        } catch {
          // non-blocking timeline log
        }
        notify(`Followed up with ${job.company_name} — snoozed ${FOLLOW_UP_SNOOZE_DAYS} days`);
      } else if (action === 'heard_back') {
        await api.updateJob(job.id, { status: 'screening' });
        try {
          await api.addTimelineEvent(job.id, 'status_change', 'Candidate heard back — moved to screening');
        } catch {
          // non-blocking timeline log
        }
        notify(`${job.company_name} moved to screening`);
      } else {
        await api.updateJob(job.id, { status: 'rejected', follow_up_at: null });
        try {
          await api.addTimelineEvent(job.id, 'status_change', 'Marked rejected from Focus');
        } catch {
          // non-blocking timeline log
        }
        notify(`${job.company_name} marked rejected`);
      }
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update job', true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleSkipJob = async (job: Job) => {
    if (busyJobId === job.id) return;
    setBusyJobId(job.id);
    try {
      await api.updateJob(job.id, { status: 'skipped' });
      notify(`Skipped ${job.title} at ${job.company_name}`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to skip job', true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleDueCounterClick = () => {
    if (dueTotal > 0 && dueSectionRef.current) {
      dueSectionRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      onNavigateApplications();
    }
  };

  const totalJobs = analytics?.total_jobs ?? jobs.length;
  const avgRecChance = analytics?.avg_match_score_recommended;
  const lastSyncAdded = sync.summary?.added;
  const lastSyncWhen = sync.task.finished_at ? formatShortDate(sync.task.finished_at) : null;

  if (loading && jobs.length === 0) {
    return (
      <div className="rd-focus" style={{ gap: 16 }} aria-busy="true" aria-label="Loading Focus workspace">
        <div className="rd-focus-metrics">
          {[0, 1, 2].map((i) => (
            <div key={i} className="rd-focus-metric" style={{ cursor: 'default' }}>
              <span className="rd-focus-metric-val rd-muted tabular">—</span>
              <span className="rd-focus-metric-lbl">Loading…</span>
            </div>
          ))}
        </div>
        <div className="rd-card">
          <div className="rd-empty" style={{ padding: '32px 20px' }}>
            Loading your workspace…
          </div>
        </div>
      </div>
    );
  }

  if (jobs.length === 0 && totalJobs === 0) {
    return (
      <div className="rd-focus" style={{ gap: 16 }}>
        <div className="rd-card">
          <div className="rd-empty" style={{ padding: '44px 24px', textAlign: 'center' }}>
            <h2 style={{ margin: '0 0 8px', fontSize: 18, fontWeight: 600 }}>
              Start your focused job pipeline
            </h2>
            <p className="rd-muted" style={{ margin: '0 auto 20px', maxWidth: 460 }}>
              Add your first role manually, connect company boards in Settings, or load sample data to explore the daily review flow.
            </p>
            <div style={{ display: 'inline-flex', gap: 10, flexWrap: 'wrap', justifyContent: 'center' }}>
              <button type="button" className="btn btn-primary" onClick={onAddJob}>
                <Plus size={15} /> Add Your First Job
              </button>
              <button type="button" className="btn" onClick={onLoadDemo}>
                <Sparkles size={15} /> Load Demo Data
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="rd-focus" style={{ gap: 16 }}>
      {/* Compact manual sync/health strip */}
      <div className="rd-focus-sync-strip" role="region" aria-label="Sync status">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 600 }}>
            {sync.running ? `Syncing (${sync.doneCount}/${sync.totalCount || '?'})` : 'Last Sync'}
          </span>
          {lastSyncWhen && <span className="muted tabular">· {lastSyncWhen}</span>}
          {typeof lastSyncAdded === 'number' && (
            <span style={{ color: 'var(--success)', fontWeight: 600 }} className="tabular">
              · +{lastSyncAdded} new
            </span>
          )}
          <button
            type="button"
            className="btn-link tabular"
            style={{ fontSize: 12.5, textDecoration: 'none' }}
            onClick={() => onNavigatePipeline('needs_jd')}
          >
            · {needsJdCount} Needs JD
          </button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            style={{ minHeight: 28 }}
            onClick={onNavigateSettings}
          >
            Sources &amp; Sync
          </button>
          <button
            type="button"
            className="btn btn-sm"
            style={{ minHeight: 28 }}
            disabled={sync.running}
            onClick={() => void sync.startSync(geminiConfigured)}
          >
            <RefreshCw size={13} className={sync.running ? 'spin' : ''} aria-hidden="true" />
            {sync.running ? 'Syncing…' : 'Sync Now'}
          </button>
        </div>
      </div>

      {/* Gentle post-Apply return prompt */}
      {returnPromptJob && (
        <div
          className="rd-focus-sync-strip"
          role="status"
          aria-live="polite"
          style={{ background: 'var(--primary-soft)', borderColor: 'var(--primary)' }}
        >
          <span style={{ color: 'var(--primary-soft-text)' }}>
            Did you submit your application to <strong>{returnPromptJob.company_name}</strong> — {returnPromptJob.title}?
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              onClick={() => {
                const jobToLog = returnPromptJob;
                setReturnPromptJob(null);
                onRequestMarkApplied(jobToLog);
              }}
            >
              Log Application
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minHeight: 28, color: 'var(--primary-soft-text)' }}
              onClick={() => setReturnPromptJob(null)}
            >
              Not yet
            </button>
          </div>
        </div>
      )}

      {/* Compact inline counters */}
      <div className="rd-focus-metrics" role="region" aria-label="Focus summary">
        <button
          type="button"
          className="rd-focus-metric"
          onClick={() => onNavigatePipeline('recommended')}
        >
          <span className="rd-focus-metric-val tabular">{strongUnreviewedCount}</span>
          <span className="rd-focus-metric-lbl">
            Strong Unreviewed
            {typeof avgRecChance === 'number' && Number.isFinite(avgRecChance)
              ? ` · Avg Chance ${Math.round(avgRecChance)}%`
              : ''}
          </span>
        </button>
        <button type="button" className="rd-focus-metric" onClick={handleDueCounterClick}>
          <span className="rd-focus-metric-val tabular">{dueTotal}</span>
          <span className="rd-focus-metric-lbl">
            Follow-ups Due
            {dueTotal > 0 ? ` · ${overdueCount} overdue` : ''}
          </span>
        </button>
        <button type="button" className="rd-focus-metric" onClick={onNavigateApplications}>
          <span className="rd-focus-metric-val tabular">{activeCount}</span>
          <span className="rd-focus-metric-lbl">Active Tracked</span>
        </button>
      </div>

      {/* Section 1: Top 5 Worth Reviewing Now */}
      <section className="rd-focus-section" aria-label="Worth reviewing now">
        <div className="rd-section-title">
          <span>Worth Reviewing Now</span>
          <span className="rd-muted">
            {worthReviewing.length > 0
              ? relaxedTierFallback
                ? `Top ${worthReviewing.length} full-JD roles by Chance (tier relaxed)`
                : `Top ${worthReviewing.length} diverse full-JD roles by Chance`
              : 'Up to date'}
          </span>
        </div>
        <div className="rd-focus-list">
          {worthReviewing.length === 0 ? (
            <div className="rd-empty">
              <div style={{ marginBottom: 10 }}>
                No unreviewed full-JD roles match the Focus bar right now.
              </div>
              <button
                type="button"
                className="btn btn-sm"
                style={{ minHeight: 28 }}
                onClick={() => onNavigatePipeline('recommended')}
              >
                Open full Pipeline <ArrowRight size={14} />
              </button>
            </div>
          ) : (
            worthReviewing.map((job, idx) => {
              const chance = getEffectiveChance(job);
              const scoreStyle = getScoreBadgeStyle(chance, job.match_details?.blocked);
              const metaParts = buildRoleMeta(job);
              const showHealthcare = Boolean(job.enrichment?.healthcare_edge);
              const showAiMatch = !showHealthcare && isAiMatch(job);
              const applyUrl = safeHttpUrl(job.apply_url || job.canonical_url);
              const isBusy = busyJobId === job.id;
              const isFirstRow = idx === 0;
              const compBand = job.enrichment?.comp_band_lpa;
              const isJdComp = job.enrichment?.comp_source === 'jd_listed';

              return (
                <div className="rd-focus-row" key={job.id} style={{ padding: '11px 16px' }}>
                  <span
                    className="rd-focus-score tabular"
                    style={scoreStyle}
                    title={`Chance: ${chance}% · Fit: ${job.match_score}%`}
                  >
                    {job.match_details?.blocked ? '—' : `${chance}%`}
                  </span>
                  <button
                    type="button"
                    className="rd-focus-row-main-btn"
                    onClick={() => onOpenPipelineJob(job)}
                  >
                    <span className="rd-focus-row-title">
                      <span>{job.title}</span>
                      <span className="rd-muted"> · {job.company_name}</span>
                    </span>
                    <span className="rd-focus-row-meta">
                      {metaParts.length > 0 && (
                        <span className="rd-muted">{metaParts.join(' · ')}</span>
                      )}
                      {compBand && (
                        <span
                          className={`badge ${isJdComp ? 'rd-comp-jd' : 'rd-comp-est'}`}
                          style={{ fontSize: 11, padding: '1px 7px' }}
                          title={isJdComp ? 'Compensation listed directly in the JD' : 'Unverified static Bengaluru SDE-2 seed estimate'}
                        >
                          {isJdComp ? compBand : `Seed Est. ${compBand}`}
                        </span>
                      )}
                      {showHealthcare && (
                        <span
                          className="badge"
                          style={{
                            background: 'var(--success-soft)',
                            color: 'var(--success)',
                            fontSize: 11,
                          }}
                        >
                          Healthcare Edge
                        </span>
                      )}
                      {showAiMatch && (
                        <span
                          className="badge"
                          style={{
                            background: 'var(--primary-soft)',
                            color: 'var(--primary-soft-text)',
                            fontSize: 11,
                          }}
                        >
                          AI ✓
                        </span>
                      )}
                    </span>
                  </button>
                  <div className="rd-focus-row-actions">
                    {applyUrl ? (
                      <a
                        href={applyUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={`btn btn-sm ${isFirstRow ? 'btn-primary' : ''}`}
                        style={{ minHeight: 28 }}
                        onClick={() => setPendingApplyJob(job)}
                      >
                        Apply <ArrowUpRight size={13} />
                      </a>
                    ) : (
                      <button
                        type="button"
                        className={`btn btn-sm ${isFirstRow ? 'btn-primary' : ''}`}
                        style={{ minHeight: 28 }}
                        disabled={isBusy}
                        onClick={() => onOpenPipelineJob(job)}
                      >
                        Review <ArrowRight size={13} />
                      </button>
                    )}
                    {applyUrl && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ minHeight: 28 }}
                        disabled={isBusy}
                        onClick={() => onOpenPipelineJob(job)}
                      >
                        Review
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      style={{ minHeight: 28 }}
                      disabled={isBusy}
                      onClick={() => onRequestMarkApplied(job)}
                    >
                      Applied
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      style={{ minHeight: 28, minWidth: 28, padding: '0 6px' }}
                      disabled={isBusy}
                      title="Skip this role"
                      aria-label={`Skip ${job.title} at ${job.company_name}`}
                      onClick={() => void handleSkipJob(job)}
                    >
                      <X size={14} />
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
        {worthReviewing.length > 0 && (
          <div className="rd-focus-footer" style={{ paddingTop: 0 }}>
            <span className="rd-muted" style={{ fontSize: 12 }}>
              Showing top {worthReviewing.length} full-JD (≥300 chars) unreviewed roles ranked by Chance.
            </span>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              style={{ minHeight: 28 }}
              onClick={() => onNavigatePipeline('recommended')}
            >
              Open full Pipeline <ArrowRight size={14} />
            </button>
          </div>
        )}
      </section>

      {/* Section 2: Capped Due Follow-ups */}
      <section
        ref={dueSectionRef}
        id="focus-due-followups"
        className="rd-focus-section"
        aria-label="Due follow-ups"
      >
        <div className="rd-section-title">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span>Due Follow-ups</span>
            {dueTotal > 0 && (
              <span className="rd-muted tabular" style={{ fontWeight: 400, fontSize: 12 }}>
                {overdueCount > 0 ? `${overdueCount} overdue` : ''}
                {overdueCount > 0 && upcomingCount > 0 ? ' · ' : ''}
                {upcomingCount > 0 ? `${upcomingCount} upcoming` : ''}
              </span>
            )}
          </span>
          {dueTotal > 0 && (
            <a
              href="#/applications"
              onClick={(e) => {
                e.preventDefault();
                onNavigateApplications();
              }}
              style={{ fontSize: 12.5, fontWeight: 500, whiteSpace: 'nowrap' }}
            >
              View all ({dueTotal}) →
            </a>
          )}
        </div>

        {duePreview.length === 0 ? (
          <div className="rd-muted" style={{ fontSize: 13 }}>
            No follow-ups due today.
          </div>
        ) : (
          <div className="rd-focus-list">
            {duePreview.map(({ item: job, urgency }) => {
              const isBusy = busyJobId === job.id;
              const statusMeta = getStatusMeta(job.status);
              const refDate = formatShortDate(job.follow_up_at || job.applied_at);
              const urgencyBadgeStyle =
                urgency === 'overdue'
                  ? { background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 11 }
                  : urgency === 'applied_7d'
                    ? { background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 11 }
                    : {
                        background: 'var(--surface-alt)',
                        color: 'var(--text-muted)',
                        border: '1px solid var(--border)',
                        fontSize: 11,
                      };
              const urgencyLabel =
                urgency === 'overdue'
                  ? 'Overdue'
                  : urgency === 'applied_7d'
                    ? 'Applied ≥7d'
                    : 'Upcoming';

              return (
                <div className="rd-focus-row" key={job.id} style={{ padding: '11px 16px' }}>
                  <button
                    type="button"
                    className="rd-focus-row-main-btn"
                    onClick={() => onOpenPipelineJob(job)}
                  >
                    <span className="rd-focus-row-title">
                      <span>{job.title}</span>
                      <span className="rd-muted"> · {job.company_name}</span>
                    </span>
                    <span className="rd-focus-row-meta">
                      <span
                        className={statusMeta.badgeClass}
                        data-kind={job.status}
                        style={{
                          background: cssVar(statusMeta.softVar),
                          color: cssVar(statusMeta.colorVar),
                        }}
                      >
                        {statusMeta.label}
                      </span>
                      <span className="badge" style={urgencyBadgeStyle}>
                        {urgencyLabel}
                      </span>
                      {refDate && (
                        <span className="rd-muted tabular">
                          {job.follow_up_at ? `Due ${refDate}` : `Applied ${refDate}`}
                        </span>
                      )}
                    </span>
                  </button>
                  <div className="rd-focus-row-actions">
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ minHeight: 28 }}
                      disabled={isBusy}
                      onClick={() => void handleFollowUpAction(job, 'followed_up')}
                    >
                      Followed Up
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ minHeight: 28 }}
                      disabled={isBusy}
                      onClick={() => void handleFollowUpAction(job, 'heard_back')}
                    >
                      Heard Back
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      style={{ minHeight: 28 }}
                      disabled={isBusy}
                      onClick={() => void handleFollowUpAction(job, 'rejected')}
                    >
                      Rejected
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Quiet bottom status line */}
      <footer className="rd-focus-footer">
        <span className="rd-muted tabular">
          {companiesCount} watched {companiesCount === 1 ? 'company' : 'companies'}
          {enterprisePortalCount > 0
            ? ` · ${enterprisePortalCount} enterprise ${enterprisePortalCount === 1 ? 'portal' : 'portals'}`
            : ''}
          {` · ${activeCount} active tracked`}
        </span>
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          style={{ minHeight: 28 }}
          onClick={onNavigateSettings}
        >
          Sync &amp; Sources <ArrowRight size={13} />
        </button>
      </footer>
    </div>
  );
}
