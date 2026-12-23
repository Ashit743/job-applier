import { useMemo, useRef, useState } from 'react';
import { ArrowRight, Plus, Sparkles, X } from 'lucide-react';
import { api } from '../api';
import type { AnalyticsData, Job } from '../types';
import { formatShortDate } from '../components/StatusBadge';
import {
  hasHardMismatch,
  isAiMatch,
  isAiMismatch,
  isClosedOutcome,
  isInPipeline,
  isVerifiedTier,
} from '../utils/jobFilters';

export type FocusQuickFilter =
  | 'recommended'
  | 'top'
  | 'direct_ats'
  | 'stretch'
  | 'go'
  | 'pipeline'
  | 'all';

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
const MAX_FOCUS_ROLES = 8;
const MIN_FULL_JD_CHARS = 300;
const STRONG_SCORE_THRESHOLD = 70;
const FOLLOW_UP_SNOOZE_DAYS = 5;

const WORK_MODE_LABEL: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'Onsite',
};

function getJdLength(job: Job): number {
  return job.jd_len ?? job.jd_raw?.length ?? 0;
}

function getEffectiveScore(job: Job): number {
  return job.match_details?.acceptance_score ?? job.match_score ?? 0;
}

function getScoreToneClass(score: number, blocked?: boolean): string {
  if (blocked) return 'rd-score-muted';
  if (score >= 75) return 'rd-score-high';
  if (score >= 55) return 'rd-score-mid';
  return 'rd-score-low';
}

function getDateValue(job: Job): number {
  const ref = job.date_posted || job.discovered_at;
  if (!ref) return 0;
  const ts = new Date(ref).getTime();
  return Number.isNaN(ts) ? 0 : ts;
}

function isEligibleUnreviewed(job: Job): boolean {
  return (
    job.status === 'discovered' &&
    !isClosedOutcome(job) &&
    !job.listing_closed &&
    getJdLength(job) >= MIN_FULL_JD_CHARS &&
    !isAiMismatch(job) &&
    !hasHardMismatch(job)
  );
}

function pickDiverseRoles(candidates: Job[], seedCounts?: Map<string, number>, limit = MAX_FOCUS_ROLES): Job[] {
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
  if (job.date_posted) {
    const formatted = formatShortDate(job.date_posted);
    if (formatted !== '—') parts.push(formatted);
  }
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
  const dueSectionRef = useRef<HTMLElement | null>(null);
  const [busyJobId, setBusyJobId] = useState<number | null>(null);

  const dueFollowUps = analytics?.due_follow_ups ?? [];

  const { activeCount, strongUnreviewedCount, worthReviewing, relaxedTierFallback } = useMemo(() => {
    const active = jobs.filter(isInPipeline).length;
    const eligible = jobs
      .filter(isEligibleUnreviewed)
      .sort((a, b) => {
        const scoreDiff = getEffectiveScore(b) - getEffectiveScore(a);
        if (scoreDiff !== 0) return scoreDiff;
        return getDateValue(b) - getDateValue(a);
      });

    const verified = eligible.filter(isVerifiedTier);
    const strongCount = verified.filter((j) => getEffectiveScore(j) >= STRONG_SCORE_THRESHOLD).length;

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
          // Non-blocking timeline log; follow-up date is already updated.
        }
        notify(`Followed up with ${job.company_name} — snoozed ${FOLLOW_UP_SNOOZE_DAYS} days`);
      } else if (action === 'heard_back') {
        await api.updateJob(job.id, { status: 'screening' });
        try {
          await api.addTimelineEvent(
            job.id,
            'status_change',
            'Candidate heard back — moved to screening',
          );
        } catch {
          // Non-blocking timeline log; status is already updated.
        }
        notify(`${job.company_name} moved to screening`);
      } else {
        await api.updateJob(job.id, { status: 'rejected', follow_up_at: null });
        try {
          await api.addTimelineEvent(job.id, 'status_change', 'Marked rejected from Focus');
        } catch {
          // Non-blocking timeline log; status is already updated.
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
    if (dueFollowUps.length > 0 && dueSectionRef.current) {
      dueSectionRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      onNavigateApplications();
    }
  };

  const totalJobs = analytics?.total_jobs ?? jobs.length;

  if (loading && jobs.length === 0) {
    return (
      <div className="rd-focus" aria-busy="true" aria-label="Loading Focus workspace">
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
      <div className="rd-focus">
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
    <div className="rd-focus">
      {/* Compact inline counters */}
      <div className="rd-focus-metrics" role="region" aria-label="Focus summary">
        <button type="button" className="rd-focus-metric" onClick={onNavigateApplications}>
          <span className="rd-focus-metric-val tabular">{activeCount}</span>
          <span className="rd-focus-metric-lbl">Active</span>
        </button>
        <button type="button" className="rd-focus-metric" onClick={handleDueCounterClick}>
          <span className="rd-focus-metric-val tabular">{dueFollowUps.length}</span>
          <span className="rd-focus-metric-lbl">Follow-ups Due</span>
        </button>
        <button
          type="button"
          className="rd-focus-metric"
          onClick={() => onNavigatePipeline('recommended')}
        >
          <span className="rd-focus-metric-val tabular">{strongUnreviewedCount}</span>
          <span className="rd-focus-metric-lbl">Strong Unreviewed</span>
        </button>
      </div>

      {/* Section 1: Due Follow-ups */}
      {dueFollowUps.length > 0 ? (
        <section
          ref={dueSectionRef}
          id="focus-due-followups"
          className="rd-focus-section"
          aria-label="Due follow-ups"
        >
          <div className="rd-section-title">
            <span>Due Follow-ups</span>
            <span className="rd-muted tabular">{dueFollowUps.length} due</span>
          </div>
          <div className="rd-card">
            <div className="rd-focus-list">
              {dueFollowUps.map((job) => {
                const isBusy = busyJobId === job.id;
                const refDate = formatShortDate(job.follow_up_at || job.applied_at);
                return (
                  <div className="rd-focus-row" key={job.id}>
                    <div
                      className="rd-focus-row-main"
                      role="button"
                      tabIndex={0}
                      style={{ cursor: 'pointer' }}
                      onClick={() => onOpenPipelineJob(job)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onOpenPipelineJob(job);
                        }
                      }}
                    >
                      <div className="rd-focus-row-title">
                        <span>{job.title}</span>
                        <span className="rd-muted"> · {job.company_name}</span>
                      </div>
                      <div className="rd-focus-row-meta">
                        <span className="badge badge-status" data-kind={job.status}>
                          {job.status}
                        </span>
                        {refDate !== '—' && (
                          <span className="rd-muted tabular">
                            {job.follow_up_at ? `Due ${refDate}` : `Applied ${refDate}`}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="rd-focus-row-actions">
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={isBusy}
                        onClick={() => handleFollowUpAction(job, 'followed_up')}
                      >
                        Followed Up
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={isBusy}
                        onClick={() => handleFollowUpAction(job, 'heard_back')}
                      >
                        Heard Back
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={isBusy}
                        onClick={() => handleFollowUpAction(job, 'rejected')}
                      >
                        Rejected
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      ) : (
        <div className="rd-muted" style={{ fontSize: 13 }}>
          No follow-ups due today.
        </div>
      )}

      {/* Section 2: Worth Reviewing Now */}
      <section className="rd-focus-section" aria-label="Worth reviewing now">
        <div className="rd-section-title">
          <span>Worth Reviewing Now</span>
          <span className="rd-muted">
            {worthReviewing.length > 0
              ? relaxedTierFallback
                ? `Top ${worthReviewing.length} full-JD roles (tier relaxed)`
                : `Top ${worthReviewing.length} diverse full-JD roles`
              : 'Up to date'}
          </span>
        </div>
        <div className="rd-card">
          {worthReviewing.length === 0 ? (
            <div className="rd-empty">
              <div style={{ marginBottom: 10 }}>
                No unreviewed full-JD roles match the Focus bar right now.
              </div>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onNavigatePipeline('recommended')}
              >
                Open full Pipeline <ArrowRight size={14} />
              </button>
            </div>
          ) : (
            <div className="rd-focus-list">
              {worthReviewing.map((job) => {
                const score = getEffectiveScore(job);
                const scoreCls = getScoreToneClass(score, job.match_details?.blocked);
                const metaParts = buildRoleMeta(job);
                const showHealthcare = Boolean(job.enrichment?.healthcare_edge);
                const showAiMatch = !showHealthcare && isAiMatch(job);
                const isBusy = busyJobId === job.id;

                return (
                  <div className="rd-focus-row" key={job.id}>
                    <span
                      className={`rd-focus-score tabular ${scoreCls}`}
                      title={`Match acceptability score: ${score}%`}
                    >
                      {job.match_details?.blocked ? '—' : `${score}`}
                    </span>
                    <div
                      className="rd-focus-row-main"
                      role="button"
                      tabIndex={0}
                      style={{ cursor: 'pointer' }}
                      onClick={() => onOpenPipelineJob(job)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onOpenPipelineJob(job);
                        }
                      }}
                    >
                      <div className="rd-focus-row-title">
                        <span>{job.title}</span>
                        <span className="rd-muted"> · {job.company_name}</span>
                      </div>
                      <div className="rd-focus-row-meta">
                        {metaParts.length > 0 && (
                          <span className="rd-muted">{metaParts.join(' · ')}</span>
                        )}
                        {showHealthcare && (
                          <span className="badge" style={{ fontSize: 11 }}>
                            Healthcare Edge
                          </span>
                        )}
                        {showAiMatch && (
                          <span className="badge" style={{ fontSize: 11 }}>
                            AI ✓
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="rd-focus-row-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={isBusy}
                        onClick={() => onOpenPipelineJob(job)}
                      >
                        Review <ArrowRight size={13} />
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={isBusy}
                        onClick={() => onRequestMarkApplied(job)}
                      >
                        Applied
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={isBusy}
                        title="Skip this role"
                        aria-label={`Skip ${job.title} at ${job.company_name}`}
                        onClick={() => handleSkipJob(job)}
                      >
                        <X size={14} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
          {worthReviewing.length > 0 && (
            <div className="rd-focus-footer">
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => onNavigatePipeline('recommended')}
              >
                Open full Pipeline <ArrowRight size={14} />
              </button>
            </div>
          )}
        </div>
      </section>

      {/* Quiet bottom sync status line */}
      <footer className="rd-focus-footer">
        <span className="rd-muted tabular">
          {companiesCount} watched {companiesCount === 1 ? 'company' : 'companies'}
          {enterprisePortalCount > 0
            ? ` · ${enterprisePortalCount} enterprise ${enterprisePortalCount === 1 ? 'portal' : 'portals'}`
            : ''}
          {` · ${activeCount} active tracked`}
        </span>
        <button type="button" className="btn btn-sm btn-ghost" onClick={onNavigateSettings}>
          Sync &amp; Sources <ArrowRight size={13} />
        </button>
      </footer>
    </div>
  );
}
