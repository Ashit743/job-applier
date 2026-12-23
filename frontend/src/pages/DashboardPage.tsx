import { ArrowRight, CalendarClock, Sparkles } from 'lucide-react';
import type { AnalyticsData } from '../types';
import { AtsBadge, StatusBadge, formatShortDate } from '../components/StatusBadge';
import type { QuickFilter } from './JobsPage';

interface Props {
  analytics: AnalyticsData | null;
  onOpenJob: (jobId: number, queueIds?: number[]) => void;
  onNavigateJobs: (pill?: QuickFilter) => void;
  onLoadDemo: () => void;
  onAddJob: () => void;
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
};

function BreakdownCard({ title, data }: { title: string; data: Record<string, number> }) {
  const entries = Object.entries(data).filter(([, v]) => v > 0);
  const max = Math.max(1, ...entries.map(([, v]) => v));
  return (
    <div className="card">
      <h3 className="card-title">{title}</h3>
      {entries.length === 0 ? (
        <div className="muted">No data yet.</div>
      ) : (
        entries.map(([key, val]) => (
          <div className="bar-row" key={key}>
            <span className="bar-label">
              {LABEL_MAP[key] || key.replace('_', ' ').replace(/\b\w/g, (c) => c.toUpperCase())}
            </span>
            <div className="bar-track">
              <div className="bar-fill" style={{ width: `${(val / max) * 100}%` }} />
            </div>
            <span className="bar-val">{val}</span>
          </div>
        ))
      )}
    </div>
  );
}

export function DashboardPage({
  analytics,
  onOpenJob,
  onNavigateJobs,
  onLoadDemo,
  onAddJob,
}: Props) {
  if (!analytics) return <div className="muted">Loading dashboard...</div>;

  const closedApplied =
    (analytics.by_status.rejected ?? 0) +
    (analytics.by_status.ghosted ?? 0) +
    (analytics.by_status.withdrawn ?? 0);
  const activeApplied = Math.max(0, analytics.applied_count - closedApplied);

  return (
    <div>
      {analytics.total_jobs === 0 && (
        <div className="card" style={{ marginBottom: 20, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 14 }}>
          <div>
            <h3 style={{ margin: '0 0 4px' }}>Welcome to your local Job Applier &amp; Tracker</h3>
            <div className="muted">
              Add your first job manually, sync a Greenhouse/Lever/Ashby company board, or load sample jobs to explore the pipeline.
            </div>
          </div>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn" onClick={onLoadDemo}>
              <Sparkles size={15} /> Load Sample Data
            </button>
            <button className="btn btn-primary" onClick={onAddJob}>
              Add First Job
            </button>
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 className="card-title">
          <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <CalendarClock size={16} /> Due Follow-ups &amp; Stale Applications
          </span>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-primary btn-sm" onClick={() => onNavigateJobs('recommended')}>
              Apply from Job Pipeline <ArrowRight size={14} />
            </button>
            <button className="btn btn-ghost btn-sm" onClick={() => onNavigateJobs('pipeline')}>
              Active Pipeline <ArrowRight size={14} />
            </button>
          </div>
        </h3>
        {analytics.due_follow_ups.length === 0 ? (
          <div className="muted">You&apos;re all caught up — no follow-ups due in the next 3 days.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Role / Company</th>
                  <th>Platform</th>
                  <th>Status</th>
                  <th>Follow-up / Applied</th>
                </tr>
              </thead>
              <tbody>
                {analytics.due_follow_ups.map((job) => (
                  <tr key={job.id} className="clickable" onClick={() => onOpenJob(job.id)}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{job.title}</div>
                      <div className="muted">{job.company_name}</div>
                    </td>
                    <td><AtsBadge ats={job.ats_type} /></td>
                    <td><StatusBadge status={job.status} /></td>
                    <td className="muted tabular">{formatShortDate(job.follow_up_at || job.applied_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Clickable KPI Cards */}
      <div className="kpi-grid">
        <button type="button" className="kpi-card clickable-card" onClick={() => onNavigateJobs('all')}>
          <div className="kpi-label">Total Tracked</div>
          <div className="kpi-value">{analytics.total_jobs}</div>
          <div className="kpi-sub">Click to view all jobs</div>
        </button>
        <button type="button" className="kpi-card clickable-card" onClick={() => onNavigateJobs('pipeline')}>
          <div className="kpi-label">Applied</div>
          <div className="kpi-value">{analytics.applied_count}</div>
          <div className="kpi-sub">{activeApplied} active · {closedApplied} rejected/closed</div>
        </button>
        <button type="button" className="kpi-card clickable-card" onClick={() => onNavigateJobs('pipeline')}>
          <div className="kpi-label">Response Rate</div>
          <div className="kpi-value">{analytics.response_rate}%</div>
          <div className="kpi-sub">{analytics.responded_count} responded of {analytics.applied_count}</div>
        </button>
        <button type="button" className="kpi-card clickable-card" onClick={() => onNavigateJobs('pipeline')}>
          <div className="kpi-label">Interviews / Offers</div>
          <div className="kpi-value">
            {analytics.interview_count} <span style={{ fontSize: 16, color: 'var(--text-subtle)' }}>/ {analytics.offer_count}</span>
          </div>
          <div className="kpi-sub">Active &amp; final stages</div>
        </button>
        <button type="button" className="kpi-card clickable-card" onClick={() => onNavigateJobs('recommended')}>
          <div className="kpi-label">Avg Match Score</div>
          <div className="kpi-value">{analytics.avg_match_score}%</div>
          <div className="kpi-sub">Click for Recommended</div>
        </button>
      </div>

      {analytics.data_health && (
        <div className="card" style={{ marginBottom: 16, padding: '14px 18px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ fontWeight: 600, fontSize: 13.5 }}>Data Health &amp; Freshness</div>
            <div className="chip-list">
              <span className="chip good">Full JDs: <strong>{analytics.data_health.full_jd_count}/{analytics.data_health.total}</strong></span>
              <span className="chip good">Enriched: <strong>{analytics.data_health.enriched_count}/{analytics.data_health.total}</strong></span>
              <span className="chip">Work Mode Known: <strong>{analytics.data_health.work_mode_known_count}/{analytics.data_health.total}</strong></span>
              <span className="chip" style={analytics.data_health.evergreen_60d_count > 0 ? { background: 'var(--warning-soft)', color: 'var(--warning)' } : undefined}>
                Evergreen &gt;60d: <strong>{analytics.data_health.evergreen_60d_count}</strong>
              </span>
              <span className="chip">Undated: <strong>{analytics.data_health.undated_count}</strong></span>
            </div>
          </div>
          {analytics.outcome_insights && (
            <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
              Outcomes ({analytics.applied_count}): 9–11 AM {analytics.outcome_insights.by_apply_window.morning_9_11_ist?.responded ?? 0}/{analytics.outcome_insights.by_apply_window.morning_9_11_ist?.applied ?? 0} · Ref {analytics.outcome_insights.by_referral.with_referral?.responded ?? 0}/{analytics.outcome_insights.by_referral.with_referral?.applied ?? 0} · Direct {analytics.outcome_insights.by_referral.direct_no_ref?.responded ?? 0}/{analytics.outcome_insights.by_referral.direct_no_ref?.applied ?? 0}
            </div>
          )}
        </div>
      )}

      <div className="grid-2">
        <BreakdownCard title="Pipeline Breakdown" data={analytics.by_status} />
        <BreakdownCard title="By ATS / Platform" data={analytics.by_ats} />
      </div>
    </div>
  );
}
