import { RefreshCw } from 'lucide-react';
import type { AnalyticsData, FunnelCounts } from '../types';
import type { QuickFilter } from '../utils/jobFilters';

export type InsightsQuickFilter = QuickFilter;

interface Props {
  analytics: AnalyticsData | null;
  online?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onNavigatePipeline: (pill?: InsightsQuickFilter) => void;
  onNavigateApplications: () => void;
}

const OUTCOME_MIN_N = 5;

const LABEL_MAP: Record<string, string> = {
  linkedin: 'LinkedIn',
  instahyre: 'Instahyre',
  naukri: 'Naukri',
  wellfound: 'Wellfound',
  cutshort: 'Cutshort',
  greenhouse: 'Greenhouse',
  lever: 'Lever',
  ashby: 'Ashby',
  smartrecruiters: 'SmartRecruiters',
  workable: 'Workable',
  recruitee: 'Recruitee',
  workday: 'Workday',
  icims: 'iCIMS',
  indeed: 'Indeed',
  custom: 'Custom',
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'Onsite',
  unknown: 'Unknown',
  direct_ats: 'Direct ATS',
  ats_sync: 'ATS Sync',
  enterprise_portal: 'Enterprise Portal',
  jibe_official: 'Jibe (Official)',
  serpapi_gjobs: 'Google Jobs (SerpApi)',
  serpapi_workday: 'Workday X-Ray',
  jsearch: 'JSearch',
  gmail: 'Gmail Alerts',
  gmail_alert: 'Gmail Alerts',
  alert_import: 'Alert Import',
  manual: 'Manual',
  jsonld: 'Careers JSON-LD',
  discovered: 'Discovered',
  shortlisted: 'Shortlisted',
  tailored: 'Tailored',
  referral_requested: 'Asked for Referral',
  applied: 'Applied',
  assessment: 'Assessment',
  screening: 'Screening',
  interview: 'Interview',
  offer: 'Offer',
  rejected: 'Rejected',
  ghosted: 'Ghosted',
  withdrawn: 'Withdrawn',
  skipped: 'Skipped',
};

const WINDOW_LABELS: Record<string, string> = {
  morning_9_11_ist: '09:00–11:00 IST',
  other_hours: 'Other Hours (IST)',
  midday_11_15_ist: '11:00–15:00 IST',
  afternoon_11_16_ist: '11:00–16:00 IST',
  afternoon_15_19_ist: '15:00–19:00 IST',
  evening_16_20_ist: '16:00–20:00 IST',
  evening_19_23_ist: '19:00–23:00 IST',
  off_hours: 'Off Hours (IST)',
  other_ist: 'Other Hours (IST)',
  unknown: 'Unspecified',
};

const REFERRAL_LABELS: Record<string, string> = {
  with_referral: 'With Referral',
  direct_no_ref: 'Direct (No Referral)',
  direct: 'Direct',
};

const STATUS_ORDER: string[] = [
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

const ACTIVE_FUNNEL_STATUSES = new Set([
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
]);

const MUTED_STATUSES = new Set(['rejected', 'ghosted', 'withdrawn', 'skipped']);

function formatLabel(key: string, map: Record<string, string> = LABEL_MAP): string {
  if (map[key]) return map[key];
  if (key.includes(':')) {
    const [prefix, sub] = key.split(':', 2);
    const pLabel = formatLabel(prefix, map);
    const sLabel = sub ? formatLabel(sub, map) : '';
    return sLabel ? `${pLabel} · ${sLabel}` : pLabel;
  }
  return key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

interface BarCardProps {
  title: string;
  subtitle?: string;
  data: Record<string, number> | undefined;
  sortMode?: 'count' | 'status';
  getTone?: (key: string) => '' | 'accent' | 'muted';
  labelMap?: Record<string, string>;
}

function BreakdownCard({
  title,
  subtitle,
  data,
  sortMode = 'count',
  getTone,
  labelMap = LABEL_MAP,
}: BarCardProps) {
  const entries = Object.entries(data ?? {}).filter(([, val]) => val > 0);
  if (sortMode === 'status') {
    entries.sort(([a], [b]) => {
      const ia = STATUS_ORDER.indexOf(a);
      const ib = STATUS_ORDER.indexOf(b);
      if (ia === -1 && ib === -1) return a.localeCompare(b);
      if (ia === -1) return 1;
      if (ib === -1) return -1;
      return ia - ib;
    });
  } else {
    entries.sort(([, a], [, b]) => b - a);
  }
  const max = Math.max(1, ...entries.map(([, val]) => val));

  return (
    <div className="rd-card">
      <div className="rd-card-header">
        <h3 className="rd-section-title" style={{ margin: 0 }}>{title}</h3>
        {subtitle && <span className="rd-muted tabular">{subtitle}</span>}
      </div>
      {entries.length === 0 ? (
        <div className="rd-empty">No data yet.</div>
      ) : (
        <div className="rd-bar-list">
          {entries.map(([key, val]) => {
            const tone = getTone ? getTone(key) : '';
            const fillClass = tone ? `rd-bar-fill ${tone}` : 'rd-bar-fill';
            const pct = Math.max(2, Math.round((val / max) * 100));
            return (
              <div className="rd-bar-row" key={key}>
                <span className="rd-bar-label" title={formatLabel(key, labelMap)}>
                  {formatLabel(key, labelMap)}
                </span>
                <div className="rd-bar-track">
                  <div className={fillClass} style={{ width: `${pct}%` }} />
                </div>
                <span className="rd-bar-count tabular">{val}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

interface BucketGroupProps {
  heading: string;
  buckets: Record<string, { applied: number; responded: number }> | undefined;
  labelMap?: Record<string, string>;
  minN?: number;
}

function OutcomeBucketGroup({ heading, buckets, labelMap, minN = OUTCOME_MIN_N }: BucketGroupProps) {
  const entries = Object.entries(buckets ?? {}).filter(([, v]) => v && v.applied > 0);
  const totalApplied = entries.reduce((sum, [, v]) => sum + (v.applied ?? 0), 0);

  if (totalApplied < minN) {
    const needed = Math.max(1, minN - totalApplied);
    const readinessText = `${heading}: ${totalApplied}/${minN} logged — needs ${needed} more application${needed === 1 ? '' : 's'} for signal.`;
    if (entries.length === 0) {
      return (
        <div className="rd-inset rd-muted tabular" style={{ fontSize: 12.5 }}>
          {readinessText}
        </div>
      );
    }
    return (
      <details className="rd-inset">
        <summary className="rd-muted tabular" style={{ cursor: 'pointer', fontSize: 12.5, fontWeight: 500 }}>
          {readinessText}
        </summary>
        <div className="rd-bar-list" style={{ marginTop: 10 }}>
          {entries.map(([key, stats]) => {
            const applied = stats.applied ?? 0;
            const responded = stats.responded ?? 0;
            const rate = applied > 0 ? Math.round((responded / applied) * 100) : 0;
            const fillClass = responded > 0 ? 'rd-bar-fill accent' : 'rd-bar-fill muted';
            return (
              <div className="rd-bar-row" key={key}>
                <span className="rd-bar-label" title={formatLabel(key, labelMap ?? LABEL_MAP)}>
                  {formatLabel(key, labelMap ?? LABEL_MAP)}
                </span>
                <div className="rd-bar-track">
                  <div className={fillClass} style={{ width: `${rate}%` }} />
                </div>
                <span className="rd-bar-count rd-bar-count-wide tabular">
                  {responded}/{applied} ({rate}%)
                </span>
              </div>
            );
          })}
        </div>
      </details>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="rd-muted tabular" style={{ fontSize: 12, fontWeight: 500 }}>
        {heading} ({totalApplied} logged)
      </div>
      <div className="rd-bar-list">
        {entries.map(([key, stats]) => {
          const applied = stats.applied ?? 0;
          const responded = stats.responded ?? 0;
          const rate = applied > 0 ? Math.round((responded / applied) * 100) : 0;
          const fillClass = responded > 0 ? 'rd-bar-fill accent' : 'rd-bar-fill muted';
          return (
            <div className="rd-bar-row" key={key}>
              <span className="rd-bar-label" title={formatLabel(key, labelMap ?? LABEL_MAP)}>
                {formatLabel(key, labelMap ?? LABEL_MAP)}
              </span>
              <div className="rd-bar-track">
                <div className={fillClass} style={{ width: `${rate}%` }} />
              </div>
              <span className="rd-bar-count rd-bar-count-wide tabular">
                {responded}/{applied} ({rate}%)
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function InsightsPage({
  analytics,
  online = true,
  error = null,
  onRetry,
  onNavigatePipeline,
  onNavigateApplications,
}: Props) {
  if (!analytics) {
    const failed = !online || Boolean(error);
    return (
      <div className="rd-insights">
        <div className="rd-card">
          <div className="rd-empty" style={{ gap: 10 }}>
            <div style={{ fontWeight: 600, color: failed ? 'var(--danger)' : undefined }}>
              {failed ? 'Insights unavailable' : 'Loading insights…'}
            </div>
            <div className="muted" style={{ fontSize: 12.5 }}>
              {error || (!online ? 'Could not reach the local backend API on port 8000.' : 'Aggregating pipeline metrics and source scorecards.')}
            </div>
            {failed && onRetry && (
              <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} onClick={onRetry}>
                <RefreshCw size={13} aria-hidden="true" /> Retry
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  const appliedCount = analytics.applied_count ?? 0;
  const applied7d = analytics.applied_7d ?? 0;
  const closedApplied =
    (analytics.by_status.rejected ?? 0) +
    (analytics.by_status.ghosted ?? 0) +
    (analytics.by_status.withdrawn ?? 0);
  const activeApplied = Math.max(0, appliedCount - closedApplied);

  const fallbackCallbackCount =
    (analytics.by_status.assessment ?? 0) +
    (analytics.by_status.screening ?? 0) +
    (analytics.by_status.interview ?? 0) +
    (analytics.by_status.offer ?? 0);
  const callbackCount = analytics.callback_count ?? fallbackCallbackCount;
  const callbackRate =
    analytics.callback_rate ??
    (appliedCount > 0 ? Math.round((callbackCount / appliedCount) * 1000) / 10 : 0);

  const activeInterviews = analytics.active_interviews ?? (analytics.by_status.interview ?? 0);
  const followUpsDue = analytics.due_follow_ups_total ?? analytics.due_follow_ups.length;
  const overdueFollowUps = analytics.overdue_follow_ups_count ?? 0;
  const avgMatchRec = analytics.avg_match_score_recommended;
  const rejectionRate = analytics.rejection_rate ?? 0;

  const funnel: FunnelCounts = analytics.funnel ?? {
    discovered: analytics.total_jobs,
    shortlisted:
      (analytics.by_status.shortlisted ?? 0) +
      (analytics.by_status.tailored ?? 0) +
      appliedCount,
    applied: appliedCount,
    callback: callbackCount,
    interview: analytics.interview_count,
    offer: analytics.offer_count,
  };
  const funnelBase = Math.max(1, funnel.discovered);
  const funnelSteps: Array<{ key: keyof FunnelCounts; label: string; value: number }> = [
    { key: 'discovered', label: 'Discovered', value: funnel.discovered },
    { key: 'shortlisted', label: 'Shortlisted', value: funnel.shortlisted },
    { key: 'applied', label: 'Applied', value: funnel.applied },
    { key: 'callback', label: 'Callback', value: funnel.callback },
    { key: 'interview', label: 'Interview', value: funnel.interview },
    { key: 'offer', label: 'Offer', value: funnel.offer },
  ];

  const dh = analytics.data_health;
  const dhTotal = Math.max(1, dh?.total ?? 0);
  const hasTierBreakdown = typeof dh?.teaser_jd_count === 'number' || typeof dh?.short_jd_count === 'number';
  const sourceTotal = Object.values(analytics.by_source ?? {}).reduce((a, b) => a + b, 0);
  const scorecardEntries = Object.entries(analytics.source_scorecard ?? {});
  const referralFunnel = analytics.referral_funnel ?? {
    asked_total: analytics.referral_requested ?? (analytics.by_status.referral_requested ?? 0),
    still_waiting: analytics.by_status.referral_requested ?? 0,
    overdue_followups: 0,
    got_referral_applied: analytics.outcome_insights?.by_referral?.with_referral?.applied ?? 0,
    no_reply_direct_applied: 0,
  };

  return (
    <div className="rd-insights">
      {/* Outcome-first balanced 4-column KPI row */}
      <div className="rd-insights-kpis-4" role="region" aria-label="Outcome metrics">
        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Applied (7d)</span>
          <span className="tabular" style={{ fontSize: 24, fontWeight: 600 }}>
            {applied7d}
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {appliedCount} total · {activeApplied} active
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Callback %</span>
          <span
            className="tabular"
            style={{ fontSize: 24, fontWeight: 600, color: callbackRate > 0 ? 'var(--success)' : undefined }}
          >
            {callbackRate}%
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {callbackCount}/{appliedCount} · {rejectionRate}% rejected
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Active Interviews</span>
          <span className="tabular" style={{ fontSize: 24, fontWeight: 600 }}>
            {activeInterviews}
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {analytics.offer_count} offer{analytics.offer_count === 1 ? '' : 's'}
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Follow-ups Due</span>
          <span
            className="tabular"
            style={{ fontSize: 24, fontWeight: 600, color: overdueFollowUps > 0 ? 'var(--danger)' : undefined }}
          >
            {followUpsDue}
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {overdueFollowUps > 0 ? `${overdueFollowUps} overdue` : 'All caught up'}
          </span>
        </button>
      </div>

      {/* Compact Conversion Funnel */}
      <div className="rd-card">
        <div className="rd-card-header">
          <h3 className="rd-section-title" style={{ margin: 0 }}>Conversion Funnel</h3>
          <button
            type="button"
            className="btn-link tabular"
            style={{ fontSize: 12, textDecoration: 'none' }}
            onClick={() => onNavigatePipeline('recommended')}
          >
            {analytics.total_jobs} tracked · Avg Chance {avgMatchRec ?? analytics.avg_match_score}%
          </button>
        </div>
        <div className="rd-funnel" role="list" aria-label="Application conversion funnel">
          {funnelSteps.map((step, i) => {
            const pct = Math.round((step.value / funnelBase) * 1000) / 10;
            const fillPct = step.value === 0 ? 0 : Math.max(4, Math.round((step.value / funnelBase) * 100));
            return (
              <div key={step.key} className="rd-funnel-step" role="listitem">
                <span className="rd-muted" style={{ fontSize: 11.5 }}>
                  {i > 0 ? '→ ' : ''}{step.label}
                </span>
                <strong className="tabular" style={{ fontSize: 18 }}>{step.value}</strong>
                <div className="rd-bar-track" style={{ height: 5 }}>
                  <div className={`rd-bar-fill ${step.key === 'offer' || step.key === 'interview' || step.key === 'callback' ? 'accent' : ''}`} style={{ width: `${fillPct}%` }} />
                </div>
                <span className="rd-muted tabular" style={{ fontSize: 11 }}>
                  {i === 0 ? '100%' : `${pct}%`}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Compact Referral Stage Funnel */}
      <div className="rd-card">
        <div className="rd-card-header">
          <h3 className="rd-section-title" style={{ margin: 0 }}>Referral Stage Funnel</h3>
          <button
            type="button"
            className="btn-link tabular"
            style={{ fontSize: 12, textDecoration: 'none' }}
            onClick={() => onNavigatePipeline('referral_requested')}
          >
            View asked roles →
          </button>
        </div>
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))',
            gap: 8,
          }}
          role="list"
          aria-label="Referral stage funnel"
        >
          <div className="rd-funnel-step" role="listitem">
            <span className="rd-muted" style={{ fontSize: 11.5 }}>Asked Total</span>
            <strong className="tabular" style={{ fontSize: 18 }}>{referralFunnel.asked_total}</strong>
          </div>
          <div className="rd-funnel-step" role="listitem">
            <span className="rd-muted" style={{ fontSize: 11.5 }}>Still Waiting</span>
            <strong className="tabular" style={{ fontSize: 18, color: referralFunnel.still_waiting > 0 ? 'var(--status-referral-requested-fg)' : undefined }}>
              {referralFunnel.still_waiting}
            </strong>
          </div>
          <div className="rd-funnel-step" role="listitem">
            <span className="rd-muted" style={{ fontSize: 11.5 }}>Overdue</span>
            <strong className="tabular" style={{ fontSize: 18, color: referralFunnel.overdue_followups > 0 ? 'var(--danger)' : undefined }}>
              {referralFunnel.overdue_followups}
            </strong>
          </div>
          <div className="rd-funnel-step" role="listitem">
            <span className="rd-muted" style={{ fontSize: 11.5 }}>Got Referral → Applied</span>
            <strong className="tabular" style={{ fontSize: 18, color: referralFunnel.got_referral_applied > 0 ? 'var(--success)' : undefined }}>
              {referralFunnel.got_referral_applied}
            </strong>
          </div>
          <div className="rd-funnel-step" role="listitem">
            <span className="rd-muted" style={{ fontSize: 11.5 }}>No Reply → Direct Applied</span>
            <strong className="tabular" style={{ fontSize: 18 }}>{referralFunnel.no_reply_direct_applied}</strong>
          </div>
        </div>
      </div>

      {/* Balanced Breakdown Charts Grid */}
      <div className="rd-insights-grid" style={{ alignItems: 'start' }}>
        <div className="rd-insights-col-stack">
          <BreakdownCard
            title="Pipeline Breakdown"
            subtitle={`${analytics.total_jobs} total`}
            data={analytics.by_status}
            sortMode="status"
            getTone={(key) => {
              if (ACTIVE_FUNNEL_STATUSES.has(key)) return 'accent';
              if (MUTED_STATUSES.has(key)) return 'muted';
              return '';
            }}
          />

          <BreakdownCard
            title="By Work Mode"
            data={analytics.by_work_mode}
            getTone={(key) => (key === 'unknown' ? 'muted' : '')}
          />

          {sourceTotal > 0 && (
            <BreakdownCard
              title="By Discovery Source"
              data={analytics.by_source}
            />
          )}
        </div>

        <BreakdownCard
          title="By ATS Platform"
          data={analytics.by_ats}
        />
      </div>

      {/* Data Health & Outcome Insights */}
      <div className="rd-insights-grid">
        <div className="rd-card">
          <div className="rd-card-header">
            <h3 className="rd-section-title" style={{ margin: 0 }}>
              Data Health &amp; Freshness
            </h3>
            {dh && (
              <span className="rd-muted tabular">{dh.total} tracked</span>
            )}
          </div>
          {!dh ? (
            <div className="rd-empty">Health metrics unavailable.</div>
          ) : (
            <div className="rd-bar-list">
              <div className="rd-bar-row">
                <span className="rd-bar-label">Full (≥1000c)</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill accent"
                    style={{ width: `${Math.round((dh.full_jd_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count rd-bar-count-wide tabular">
                  {dh.full_jd_count}/{dh.total}
                </span>
              </div>

              {hasTierBreakdown && (
                <>
                  <div className="rd-bar-row">
                    <span className="rd-bar-label">Teaser (300–999c)</span>
                    <div className="rd-bar-track">
                      <div
                        className="rd-bar-fill"
                        style={{ width: `${Math.round(((dh.teaser_jd_count ?? 0) / dhTotal) * 100)}%` }}
                      />
                    </div>
                    <span className="rd-bar-count tabular">{dh.teaser_jd_count ?? 0}</span>
                  </div>
                  <div className="rd-bar-row">
                    <span className="rd-bar-label">Short (&lt;300c)</span>
                    <div className="rd-bar-track">
                      <div
                        className="rd-bar-fill muted"
                        style={{ width: `${Math.round(((dh.short_jd_count ?? 0) / dhTotal) * 100)}%` }}
                      />
                    </div>
                    <span className="rd-bar-count tabular">{dh.short_jd_count ?? 0}</span>
                  </div>
                </>
              )}

              <div className="rd-bar-row">
                <span className="rd-bar-label">Work Mode Known</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill"
                    style={{ width: `${Math.round((dh.work_mode_known_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count rd-bar-count-wide tabular">
                  {dh.work_mode_known_count}/{dh.total}
                </span>
              </div>

              <div className="rd-bar-row">
                <span className="rd-bar-label">Evergreen &gt;60d</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill muted"
                    style={{ width: `${Math.round((dh.evergreen_60d_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count tabular">{dh.evergreen_60d_count}</span>
              </div>

              <div className="rd-bar-row">
                <span className="rd-bar-label">Undated</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill muted"
                    style={{ width: `${Math.round((dh.undated_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count tabular">{dh.undated_count}</span>
              </div>
            </div>
          )}
        </div>

        <div className="rd-card">
          <div className="rd-card-header">
            <h3 className="rd-section-title" style={{ margin: 0 }}>
              Outcome Insights
            </h3>
            <span className="rd-muted tabular">
              {appliedCount} applied · min {OUTCOME_MIN_N} per cut
            </span>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <OutcomeBucketGroup
              heading="Resume A/B"
              buckets={analytics.outcome_insights?.by_resume_variant}
            />
            <OutcomeBucketGroup
              heading="Apply Window (IST)"
              buckets={analytics.outcome_insights?.by_apply_window}
              labelMap={WINDOW_LABELS}
            />
            <OutcomeBucketGroup
              heading="Referral Lift"
              buckets={analytics.outcome_insights?.by_referral}
              labelMap={REFERRAL_LABELS}
            />
          </div>
        </div>
      </div>

      {/* Source Quality Scorecard */}
      {scorecardEntries.length > 0 && (
        <div className="rd-card">
          <div className="rd-card-header">
            <h3 className="rd-section-title" style={{ margin: 0 }}>
              Source Quality Scorecard
            </h3>
            <span className="rd-muted tabular">{scorecardEntries.length} sources</span>
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ minWidth: 680 }}>
              <thead>
                <tr>
                  <th scope="col">Source</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Runs</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Fetched</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Added</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Yield / 1k</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Errors</th>
                  <th scope="col" style={{ textAlign: 'right' }}>AI Match</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Avg Age</th>
                  <th scope="col" style={{ textAlign: 'right' }}>Callbacks</th>
                </tr>
              </thead>
              <tbody>
                {scorecardEntries.map(([srcKey, entry]) => {
                  const hasExplicitWarning = Boolean(entry.warning);
                  const isHighError = entry.error_rate_pct >= 25;
                  const isLowRoi =
                    entry.low_roi === true ||
                    (srcKey === 'jsearch' && entry.fetched >= 20 && entry.added_per_1k_fetched < 10);
                  const isJibeWarn = srcKey === 'jibe_official' && (entry.errors > 0 || hasExplicitWarning);
                  const warningText =
                    typeof entry.warning === 'string'
                      ? entry.warning
                      : entry.note || (isJibeWarn ? 'Official Jibe connector reporting errors' : isHighError ? `${entry.error_rate_pct}% run error rate` : '');

                  return (
                    <tr key={srcKey}>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                          <span style={{ fontWeight: 500 }}>{formatLabel(srcKey)}</span>
                          {(hasExplicitWarning || isHighError || isJibeWarn) && (
                            <span
                              className="badge"
                              title={warningText || 'Elevated error rate'}
                              style={{
                                background: 'var(--danger-soft)',
                                color: 'var(--danger)',
                                fontSize: 'var(--text-xs)',
                                padding: '2px 7px',
                              }}
                            >
                              {isJibeWarn || isHighError ? 'Error Warning' : 'Warning'}
                            </span>
                          )}
                          {isLowRoi && (
                            <span
                              className="badge"
                              title={entry.note || 'Low added-per-1k yield relative to fetched/quota cost'}
                              style={{
                                background: 'var(--warning-soft)',
                                color: 'var(--warning)',
                                fontSize: 'var(--text-xs)',
                                padding: '2px 7px',
                              }}
                            >
                              Low ROI
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>{entry.runs}</td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>{entry.fetched}</td>
                      <td className="tabular" style={{ textAlign: 'right', fontWeight: 600 }}>{entry.added}</td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>{entry.added_per_1k_fetched}</td>
                      <td
                        className="tabular"
                        style={{
                          textAlign: 'right',
                          color: entry.error_rate_pct > 0 ? (isHighError ? 'var(--danger)' : 'var(--warning)') : 'var(--text-muted)',
                        }}
                      >
                        {entry.runs > 0 ? `${entry.error_rate_pct}%` : '—'}
                      </td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>
                        {entry.ai_true_match_rate_pct !== null ? `${entry.ai_true_match_rate_pct}%` : '—'}
                      </td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>
                        {entry.avg_freshness_days !== null ? `${entry.avg_freshness_days}d` : '—'}
                      </td>
                      <td className="tabular muted" style={{ textAlign: 'right' }}>
                        {entry.callback_rate_pct !== null ? `${entry.callback_rate_pct}%` : '—'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
