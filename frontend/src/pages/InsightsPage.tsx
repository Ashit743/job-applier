import type { CSSProperties } from 'react';
import type { AnalyticsData } from '../types';
import type { QuickFilter } from '../utils/jobFilters';

export type InsightsQuickFilter = QuickFilter;

interface Props {
  analytics: AnalyticsData | null;
  onNavigatePipeline: (pill?: InsightsQuickFilter) => void;
  onNavigateApplications: () => void;
}

interface SourceScorecardEntry {
  runs: number;
  fetched: number;
  added: number;
  merged: number;
  filtered: number;
  errors: number;
  ai_verified: number;
  ai_match: number;
  applied: number;
  responded: number;
  added_per_1k_fetched: number;
  error_rate_pct: number;
  ai_true_match_rate_pct: number | null;
  avg_freshness_days: number | null;
  callback_rate_pct: number | null;
  warning?: string | boolean | null;
  low_roi?: boolean;
  roi_status?: string | null;
  note?: string | null;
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
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function asOptionalNumber(raw: Record<string, unknown>, key: string): number | undefined {
  const val = raw[key];
  return typeof val === 'number' && Number.isFinite(val) ? val : undefined;
}

function asScorecard(raw: Record<string, unknown>): Record<string, SourceScorecardEntry> {
  const sc = raw.source_scorecard;
  if (!sc || typeof sc !== 'object' || Array.isArray(sc)) return {};
  const out: Record<string, SourceScorecardEntry> = {};
  for (const [k, v] of Object.entries(sc as Record<string, unknown>)) {
    if (!v || typeof v !== 'object' || Array.isArray(v)) continue;
    const item = v as Record<string, unknown>;
    out[k] = {
      runs: typeof item.runs === 'number' ? item.runs : 0,
      fetched: typeof item.fetched === 'number' ? item.fetched : 0,
      added: typeof item.added === 'number' ? item.added : 0,
      merged: typeof item.merged === 'number' ? item.merged : 0,
      filtered: typeof item.filtered === 'number' ? item.filtered : 0,
      errors: typeof item.errors === 'number' ? item.errors : 0,
      ai_verified: typeof item.ai_verified === 'number' ? item.ai_verified : 0,
      ai_match: typeof item.ai_match === 'number' ? item.ai_match : 0,
      applied: typeof item.applied === 'number' ? item.applied : 0,
      responded: typeof item.responded === 'number' ? item.responded : 0,
      added_per_1k_fetched: typeof item.added_per_1k_fetched === 'number' ? item.added_per_1k_fetched : 0,
      error_rate_pct: typeof item.error_rate_pct === 'number' ? item.error_rate_pct : 0,
      ai_true_match_rate_pct: typeof item.ai_true_match_rate_pct === 'number' ? item.ai_true_match_rate_pct : null,
      avg_freshness_days: typeof item.avg_freshness_days === 'number' ? item.avg_freshness_days : null,
      callback_rate_pct: typeof item.callback_rate_pct === 'number' ? item.callback_rate_pct : null,
      warning: typeof item.warning === 'string' || typeof item.warning === 'boolean' ? item.warning : null,
      low_roi: typeof item.low_roi === 'boolean' ? item.low_roi : undefined,
      roi_status: typeof item.roi_status === 'string' ? item.roi_status : null,
      note: typeof item.note === 'string' ? item.note : null,
    };
  }
  return out;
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
        <div
          className="rd-muted tabular"
          style={{
            fontSize: 12.5,
            padding: '8px 12px',
            borderRadius: 'var(--radius-sm)',
            background: 'var(--surface-alt)',
            border: '1px solid var(--rd-hairline)',
          }}
        >
          {readinessText}
        </div>
      );
    }
    return (
      <details
        style={{
          padding: '8px 12px',
          borderRadius: 'var(--radius-sm)',
          background: 'var(--surface-alt)',
          border: '1px solid var(--rd-hairline)',
        }}
      >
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

const kpiButtonStyle: CSSProperties = {
  textAlign: 'left',
  cursor: 'pointer',
  color: 'inherit',
  font: 'inherit',
  width: '100%',
  display: 'flex',
  flexDirection: 'column',
  gap: 4,
};

export function InsightsPage({
  analytics,
  onNavigatePipeline,
  onNavigateApplications,
}: Props) {
  if (!analytics) {
    return (
      <div className="rd-insights">
        <div className="rd-card">
          <div className="rd-empty">Loading insights...</div>
        </div>
      </div>
    );
  }

  const raw = analytics as unknown as Record<string, unknown>;
  const appliedCount = analytics.applied_count ?? 0;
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
  const callbackRate =
    asOptionalNumber(raw, 'callback_rate') ??
    (appliedCount > 0 ? Math.round((fallbackCallbackCount / appliedCount) * 1000) / 10 : 0);
  const callbackCount = asOptionalNumber(raw, 'callback_count') ?? fallbackCallbackCount;

  const fallbackRejectionCount = analytics.by_status.rejected ?? 0;
  const rejectionRate =
    asOptionalNumber(raw, 'rejection_rate') ??
    (appliedCount > 0 ? Math.round((fallbackRejectionCount / appliedCount) * 1000) / 10 : 0);
  const rejectionCount = asOptionalNumber(raw, 'rejection_count') ?? fallbackRejectionCount;

  const avgMatchRec = asOptionalNumber(raw, 'avg_match_score_recommended');
  const avgMatchDisplay = avgMatchRec ?? analytics.avg_match_score;

  const dh = analytics.data_health;
  const dhTotal = Math.max(1, dh?.total ?? 0);
  const sourceTotal = Object.values(analytics.by_source ?? {}).reduce((a, b) => a + b, 0);
  const scorecardEntries = Object.entries(asScorecard(raw));

  return (
    <div className="rd-insights">
      <style>{`
        .rd-insights-kpis-balanced {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(134px, 1fr));
          gap: 12px;
        }
        .rd-insights-kpi-btn {
          transition: border-color 0.14s ease, background 0.14s ease, box-shadow 0.14s ease;
        }
        .rd-insights-kpi-btn:hover {
          border-color: var(--primary);
          background: var(--surface-alt);
        }
        .rd-insights-kpi-btn:focus-visible {
          outline: none;
          border-color: var(--primary);
          box-shadow: var(--focus-ring);
        }
        .rd-insights-col-stack {
          display: flex;
          flex-direction: column;
          gap: 14px;
          min-width: 0;
        }
        @media (max-width: 640px) {
          .rd-insights-kpis-balanced {
            grid-template-columns: repeat(2, minmax(0, 1fr));
          }
        }
      `}</style>

      {/* Balanced KPI Row */}
      <div className="rd-insights-kpis-balanced" role="region" aria-label="Pipeline metrics">
        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={() => onNavigatePipeline('all')}
        >
          <span className="rd-muted">Total Tracked</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.total_jobs}
          </span>
          <span className="rd-muted" style={{ fontSize: 11.5 }}>View all roles</span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Applied</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {appliedCount}
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {activeApplied} active · {closedApplied} closed
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Callback Rate</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600, color: callbackRate > 0 ? 'var(--success)' : undefined }}>
            {callbackRate}%
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {callbackCount} of {appliedCount} advanced
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Rejection Rate</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600, color: rejectionRate > 0 ? 'var(--danger)' : undefined }}>
            {rejectionRate}%
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {rejectionCount} of {appliedCount} rejected
          </span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Interviews</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.interview_count}
          </span>
          <span className="rd-muted" style={{ fontSize: 11.5 }}>Active &amp; past rounds</span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Offers</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.offer_count}
          </span>
          <span className="rd-muted" style={{ fontSize: 11.5 }}>Final stage</span>
        </button>

        <button
          type="button"
          className="rd-card rd-insights-kpi-btn"
          style={kpiButtonStyle}
          onClick={() => onNavigatePipeline('recommended')}
        >
          <span className="rd-muted">Avg Match</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {avgMatchDisplay}%
          </span>
          <span className="rd-muted" style={{ fontSize: 11.5 }}>
            {avgMatchRec !== undefined ? 'Recommended roles' : 'Open recommended'}
          </span>
        </button>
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
                <span className="rd-bar-label">Full JDs</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill"
                    style={{ width: `${Math.round((dh.full_jd_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count tabular">
                  {dh.full_jd_count}/{dh.total}
                </span>
              </div>

              <div className="rd-bar-row">
                <span className="rd-bar-label">Work Mode Known</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill"
                    style={{ width: `${Math.round((dh.work_mode_known_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count tabular">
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
                  <th>Source</th>
                  <th style={{ textAlign: 'right' }}>Runs</th>
                  <th style={{ textAlign: 'right' }}>Fetched</th>
                  <th style={{ textAlign: 'right' }}>Added</th>
                  <th style={{ textAlign: 'right' }}>Yield / 1k</th>
                  <th style={{ textAlign: 'right' }}>Errors</th>
                  <th style={{ textAlign: 'right' }}>AI Match</th>
                  <th style={{ textAlign: 'right' }}>Avg Age</th>
                  <th style={{ textAlign: 'right' }}>Callbacks</th>
                </tr>
              </thead>
              <tbody>
                {scorecardEntries.map(([srcKey, entry]) => {
                  const hasExplicitWarning = Boolean(entry.warning);
                  const isHighError = entry.error_rate_pct >= 25;
                  const isLowRoi =
                    entry.low_roi === true ||
                    entry.roi_status === 'low_roi' ||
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
                                fontSize: 10.5,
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
                                fontSize: 10.5,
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
