import type { CSSProperties } from 'react';
import type { AnalyticsData } from '../types';

export type InsightsQuickFilter =
  | 'recommended'
  | 'top'
  | 'direct_ats'
  | 'stretch'
  | 'go'
  | 'pipeline'
  | 'all';

interface Props {
  analytics: AnalyticsData | null;
  onNavigatePipeline: (pill?: InsightsQuickFilter) => void;
  onNavigateApplications: () => void;
}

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
  enterprise_portal: 'Enterprise Portal',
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
  return key
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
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
                <span className="rd-bar-label">{formatLabel(key, labelMap)}</span>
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
}

function OutcomeBucketGroup({ heading, buckets, labelMap }: BucketGroupProps) {
  const entries = Object.entries(buckets ?? {}).filter(([, v]) => v && v.applied > 0);
  if (entries.length === 0) return null;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="rd-muted" style={{ fontSize: 12, fontWeight: 500 }}>
        {heading}
      </div>
      <div className="rd-bar-list">
        {entries.map(([key, stats]) => {
          const applied = stats.applied ?? 0;
          const responded = stats.responded ?? 0;
          const rate = applied > 0 ? Math.round((responded / applied) * 100) : 0;
          const fillClass = responded > 0 ? 'rd-bar-fill accent' : 'rd-bar-fill muted';
          return (
            <div className="rd-bar-row" key={key}>
              <span className="rd-bar-label">{formatLabel(key, labelMap ?? LABEL_MAP)}</span>
              <div className="rd-bar-track">
                <div className={fillClass} style={{ width: `${rate}%` }} />
              </div>
              <span className="rd-bar-count tabular">
                {responded}/{applied} ({rate}%)
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function hasAnyOutcomeData(insights: AnalyticsData['outcome_insights']): boolean {
  if (!insights) return false;
  const groups = [insights.by_resume_variant, insights.by_apply_window, insights.by_referral];
  return groups.some((group) =>
    Object.values(group ?? {}).some((bucket) => (bucket?.applied ?? 0) > 0),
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

  const closedApplied =
    (analytics.by_status.rejected ?? 0) +
    (analytics.by_status.ghosted ?? 0) +
    (analytics.by_status.withdrawn ?? 0);
  const activeApplied = Math.max(0, analytics.applied_count - closedApplied);

  const dh = analytics.data_health;
  const dhTotal = Math.max(1, dh?.total ?? 0);
  const outcomeReady = hasAnyOutcomeData(analytics.outcome_insights);

  const sourceTotal = Object.values(analytics.by_source ?? {}).reduce((a, b) => a + b, 0);

  return (
    <div className="rd-insights">
      {/* Compact KPI Row */}
      <div className="rd-insights-kpis" role="region" aria-label="Pipeline metrics">
        <button
          type="button"
          className="rd-card"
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
          className="rd-card"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Applied</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.applied_count}
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {activeApplied} active · {closedApplied} closed
          </span>
        </button>

        <button
          type="button"
          className="rd-card"
          style={kpiButtonStyle}
          onClick={onNavigateApplications}
        >
          <span className="rd-muted">Response Rate</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.response_rate}%
          </span>
          <span className="rd-muted tabular" style={{ fontSize: 11.5 }}>
            {analytics.responded_count} of {analytics.applied_count} responded
          </span>
        </button>

        <button
          type="button"
          className="rd-card"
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
          className="rd-card"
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
          className="rd-card"
          style={kpiButtonStyle}
          onClick={() => onNavigatePipeline('recommended')}
        >
          <span className="rd-muted">Avg Match</span>
          <span className="tabular" style={{ fontSize: 22, fontWeight: 600 }}>
            {analytics.avg_match_score}%
          </span>
          <span className="rd-muted" style={{ fontSize: 11.5 }}>Open recommended</span>
        </button>
      </div>

      {/* Breakdown Charts Grid */}
      <div className="rd-insights-grid">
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
          title="By ATS Platform"
          data={analytics.by_ats}
        />

        {sourceTotal > 0 && (
          <BreakdownCard
            title="By Discovery Source"
            data={analytics.by_source}
          />
        )}

        <BreakdownCard
          title="By Work Mode"
          data={analytics.by_work_mode}
          getTone={(key) => (key === 'unknown' ? 'muted' : '')}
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
                <span className="rd-bar-label">Enriched</span>
                <div className="rd-bar-track">
                  <div
                    className="rd-bar-fill"
                    style={{ width: `${Math.round((dh.enriched_count / dhTotal) * 100)}%` }}
                  />
                </div>
                <span className="rd-bar-count tabular">
                  {dh.enriched_count}/{dh.total}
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
              {analytics.applied_count} applied
            </span>
          </div>
          {!outcomeReady ? (
            <div className="rd-empty">
              Log applications with the 1-tap Applied sheet to populate Resume, IST Window, and Referral conversion rates.
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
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
          )}
        </div>
      </div>
    </div>
  );
}
