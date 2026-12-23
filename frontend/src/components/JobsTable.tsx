import { Fragment, memo, useMemo } from 'react';
import { ExternalLink, Star, X } from 'lucide-react';
import { JOB_STATUSES, type Job, type JobStatus } from '../types';
import { isFreshDays, isGoTrackJob, isVerifiedTier } from '../utils/jobFilters';
import { AtsBadge } from './StatusBadge';

interface Props {
  jobs: Job[];
  selectedIds: number[];
  onToggleSelect: (id: number) => void;
  onToggleSelectAll: () => void;
  onOpenJob: (jobId: number) => void;
  onMoveStatus: (jobId: number, status: JobStatus) => void;
  onRequestMarkApplied?: (job: Job) => void;
  companyExpanderAfter?: Map<number, { companyKey: string; companyName: string; hiddenCount: number }>;
  onExpandCompany?: (companyKey: string) => void;
}

function formatAge(iso: string | null | undefined): string {
  if (!iso) return '—';
  const ms = Date.now() - new Date(iso).getTime();
  if (Number.isNaN(ms) || ms < 0) return 'Today';
  const days = Math.floor(ms / 86_400_000);
  if (days === 0) return 'Today';
  if (days === 1) return '1d';
  if (days < 30) return `${days}d`;
  return `${Math.floor(days / 30)}mo`;
}

function compactLocation(location: string, workMode: string): string {
  const mode = workMode && workMode !== 'unknown' ? workMode.charAt(0).toUpperCase() + workMode.slice(1) : '';
  const isBlr = /bengaluru|bangalore|\bblr\b/i.test(location || '');
  if (isBlr && mode) return `BLR · ${mode}`;
  if (isBlr) return 'BLR';
  if (mode) return mode;
  return location || '—';
}

interface JobRowProps {
  job: Job;
  selected: boolean;
  expander?: { companyKey: string; companyName: string; hiddenCount: number };
  onToggleSelect: (id: number) => void;
  onOpenJob: (jobId: number) => void;
  onMoveStatus: (jobId: number, status: JobStatus) => void;
  onRequestMarkApplied?: (job: Job) => void;
  onExpandCompany?: (companyKey: string) => void;
}

const JobRow = memo(function JobRow({
  job,
  selected,
  expander,
  onToggleSelect,
  onOpenJob,
  onMoveStatus,
  onRequestMarkApplied,
  onExpandCompany,
}: JobRowProps) {
  const jdLen = job.jd_len ?? (job.jd_raw || '').trim().length;
  const isShortlisted = job.status === 'shortlisted' || job.status === 'tailored';
  const isDiscovered = job.status === 'discovered';
  const acc = job.match_details?.acceptance_score ?? 0;
  const accStyle = acc >= 75
    ? { background: 'var(--success-soft)', color: 'var(--success)' }
    : acc >= 55
      ? { background: 'var(--warning-soft)', color: 'var(--warning)' }
      : { background: 'var(--danger-soft)', color: 'var(--danger)' };
  const aiLabel = job.match_details?.ai_verdict
    ? ` · AI: ${job.match_details.ai_verdict.is_true_match ? 'Match' : 'Mismatch'} (${job.match_details.ai_verdict.fit_score}%)`
    : '';
  const tooltip = [
    `Acceptability Chance: ${acc}%`,
    `Rule Match: ${job.match_score}%${aiLabel}`,
    ...(job.match_details?.acceptance_reasons || []),
  ].join(' • ');
  const isFresh = isFreshDays(job, 3);
  const isGoodFresh = job.match_score >= 70 && job.match_details?.ai_verdict?.is_true_match !== false && isVerifiedTier(job);
  const isGo = isGoTrackJob(job);

  return (
    <Fragment>
      <tr className="clickable" onClick={() => onOpenJob(job.id)}>
        <td onClick={(e) => e.stopPropagation()}>
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggleSelect(job.id)}
            aria-label={`Select ${job.title}`}
          />
        </td>
        <td>
          <div style={{ fontWeight: 600, color: 'var(--text)', lineHeight: 1.35 }}>
            {job.title}
            {isFresh && isGoodFresh && isDiscovered ? (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10 }}
                title="Fresh top match (≤3d) · Best apply window in India: 9:00–10:30 AM IST"
              >
                Fresh · Top
              </span>
            ) : isFresh ? (
              <span className="badge" style={{ marginLeft: 6, background: 'var(--primary-soft)', color: 'var(--primary-soft-text)', fontSize: 10 }}>Fresh</span>
            ) : null}
            {isGo && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--info-soft)', color: 'var(--info)', fontSize: 10 }}
                title="Preserved in Go / Future Track (AI mismatch stays accurate until you add prod Go)"
              >
                Go · Learn
              </span>
            )}
            {(job.enrichment?.evergreen_risk || job.enrichment?.freshness_flag === 'evergreen_60d_plus') && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }}
                title={job.enrichment?.evergreen_reason || 'Posted >60 days ago — may be evergreen/slow-moving'}
              >
                {job.enrichment?.evergreen_risk ? 'Evergreen' : '60d+'}
              </span>
            )}
            {(job.enrichment?.jd_completeness === 'short' || (!job.enrichment?.jd_completeness && jdLen < 300)) && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }}
                title="Snippet <300 chars — run Enrich Thin JDs or open posting before verifying"
              >
                Short JD
              </span>
            )}
            {job.enrichment?.healthcare_edge && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10 }}
                title={`Matches your Healthcare/Pharma domain edge: ${(job.enrichment.healthcare_terms || []).join(', ')}`}
              >
                Healthcare Edge
              </span>
            )}
            {job.enrichment?.notice_flag === 'immediate_30d' && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10 }}
                title="JD asks for immediate / ≤30d joiner (your notice: 90→60d)"
              >
                ≤30d?
              </span>
            )}
            {job.listing_closed && (
              <span
                className="badge"
                style={{ marginLeft: 6, background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10 }}
                title={`Posting marked closed (missed ${job.missed_sync_count ?? 0} feed sync(s) or failed liveness recheck). Tracked/applied jobs stay visible.`}
              >
                Listing Closed
              </span>
            )}
            {job.is_active === false && !job.listing_closed && (
              <span className="badge" style={{ marginLeft: 6, background: 'var(--surface-alt)', color: 'var(--text-subtle)', fontSize: 10 }}>Closed</span>
            )}
            {job.company_type === 'service_suspect' && (
              <span className="badge" style={{ marginLeft: 6, background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }} title={job.company_type_reason}>
                Service?
              </span>
            )}
          </div>
          <div style={{ marginTop: 3, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 12, color: 'var(--text-muted)' }}>
            <span style={{ fontWeight: 500, color: 'var(--text)' }}>{job.company_name}</span>
            {job.company_type === 'gcc' && (
              <span style={{ color: 'var(--primary)', fontSize: 11, fontWeight: 600 }}>GCC</span>
            )}
            {job.company_type === 'established_product' && (
              <span style={{ color: 'var(--success)', fontSize: 11, fontWeight: 600 }}>Product</span>
            )}
            {job.company_type === 'early_or_unverified' && (
              <span style={{ color: 'var(--text-subtle)', fontSize: 11 }}>Unverified</span>
            )}
            {job.match_details?.min_yoe != null && (
              <span
                style={{
                  fontSize: 11,
                  color: job.match_details.min_yoe >= 7 ? 'var(--danger)' : job.match_details.min_yoe === 6 ? 'var(--warning)' : 'var(--text-muted)',
                  fontWeight: job.match_details.min_yoe >= 6 ? 600 : 400,
                }}
              >
                · {job.match_details.min_yoe}+y{job.match_details.min_yoe === 6 ? ' Stretch' : ''}
              </span>
            )}
            {job.enrichment?.comp_band_lpa ? (
              <span
                style={{
                  fontSize: 11.5,
                  color: job.enrichment.est_25l_plus ? 'var(--success)' : 'var(--text-muted)',
                  fontWeight: 500,
                }}
                title={job.enrichment.comp_source === 'jd_listed' ? 'Listed in JD' : 'Curated Bengaluru SDE-2 benchmark estimate'}
              >
                · {job.enrichment.comp_source === 'jd_listed' ? job.enrichment.comp_band_lpa : `Est. ${job.enrichment.comp_band_lpa}`}
              </span>
            ) : (
              job.salary_text && <span>· {job.salary_text}</span>
            )}
            {(() => {
              const av = job.match_details?.ai_verdict;
              if (!av) {
                const isThin = jdLen < 300;
                const isEligible = job.status === 'discovered' && job.is_active !== false && job.company_type !== 'service';
                if (!isEligible) return null;
                return (
                  <span
                    className="badge"
                    style={{ background: 'var(--surface-alt)', color: 'var(--text-subtle)', fontSize: 10 }}
                    title={isThin ? 'No full JD (<300 chars) found — skipped from Gemini verification' : 'Queued for paced Gemini full-JD verification'}
                  >
                    {isThin ? 'No JD · Skip AI' : 'AI: Pending'}
                  </span>
                );
              }
              if (!av.is_true_match) {
                return (
                  <span
                    className="badge"
                    style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10 }}
                    title={av.verdict}
                  >
                    AI: Mismatch{av.verification_basis === 'stub_metadata' ? ' · Title' : ''}
                  </span>
                );
              }
              return (
                <span
                  className="badge"
                  style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10 }}
                  title={av.verdict}
                >
                  AI: Match{av.verification_basis === 'stub_metadata' ? ' · Title' : ''}
                </span>
              );
            })()}
          </div>
        </td>
        <td>
          <AtsBadge ats={job.ats_type} />
        </td>
        <td style={{ fontSize: 12.5, whiteSpace: 'nowrap', color: 'var(--text-muted)' }} title={job.location || ''}>
          {compactLocation(job.location, job.work_mode)}
        </td>
        <td>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 2 }} title={tooltip}>
            <span className="badge tabular" style={{ ...accStyle, fontWeight: 600 }}>
              {acc}%
            </span>
            <span className="tabular" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
              Fit {job.match_score}%{job.match_details?.ai_verdict?.is_true_match ? ' · AI' : ''}
            </span>
          </div>
        </td>
        <td className="muted tabular" style={{ fontSize: 12.5 }}>{formatAge(job.date_posted || job.discovered_at)}</td>
        <td onClick={(e) => e.stopPropagation()}>
          <select
            aria-label={`Change status for ${job.title}`}
            value={job.status}
            onChange={(e) => {
              const nextStatus = e.target.value as JobStatus;
              if (nextStatus === 'applied' && job.status !== 'applied' && onRequestMarkApplied) {
                onRequestMarkApplied(job);
                return;
              }
              onMoveStatus(job.id, nextStatus);
            }}
            className={isDiscovered ? 'status-select-quiet' : 'status-select-active'}
          >
            {JOB_STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </td>
        <td onClick={(e) => e.stopPropagation()}>
          <div className="row-actions">
            <button
              type="button"
              className={`icon-btn star ${isShortlisted ? 'on' : ''}`}
              title="Shortlist"
              onClick={() => onMoveStatus(job.id, isShortlisted ? 'discovered' : 'shortlisted')}
            >
              <Star size={14} fill={isShortlisted ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className="icon-btn skip"
              title="Skip"
              onClick={() => onMoveStatus(job.id, 'skipped')}
            >
              <X size={14} />
            </button>
            <a
              href={job.apply_url || job.canonical_url}
              target="_blank"
              rel="noopener noreferrer"
              className="icon-btn"
              title="Open posting"
            >
              <ExternalLink size={13} />
            </a>
          </div>
        </td>
      </tr>
      {expander && onExpandCompany && (
        <tr style={{ background: 'var(--surface-alt)' }}>
          <td colSpan={8} style={{ padding: '6px 14px', fontSize: 12 }}>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ fontSize: 12, padding: '2px 8px', color: 'var(--primary)' }}
              onClick={() => onExpandCompany(expander.companyKey)}
            >
              {expander.companyName} · +{expander.hiddenCount} more role{expander.hiddenCount === 1 ? '' : 's'} — Show all
            </button>
          </td>
        </tr>
      )}
    </Fragment>
  );
});

export function JobsTable({
  jobs,
  selectedIds,
  onToggleSelect,
  onToggleSelectAll,
  onOpenJob,
  onMoveStatus,
  onRequestMarkApplied,
  companyExpanderAfter,
  onExpandCompany,
}: Props) {
  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const allSelected = jobs.length > 0 && jobs.every((j) => selectedSet.has(j.id));

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th style={{ width: 32 }}>
              <input type="checkbox" checked={allSelected} onChange={onToggleSelectAll} aria-label="Select all visible jobs" />
            </th>
            <th>Role &amp; Company</th>
            <th style={{ width: 108 }}>Source</th>
            <th style={{ width: 92 }}>Mode</th>
            <th style={{ width: 88 }}>Chance</th>
            <th style={{ width: 46 }}>Age</th>
            <th style={{ width: 112 }}>Status</th>
            <th style={{ width: 102 }}>Quick</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => (
            <JobRow
              key={job.id}
              job={job}
              selected={selectedSet.has(job.id)}
              expander={companyExpanderAfter?.get(job.id)}
              onToggleSelect={onToggleSelect}
              onOpenJob={onOpenJob}
              onMoveStatus={onMoveStatus}
              onRequestMarkApplied={onRequestMarkApplied}
              onExpandCompany={onExpandCompany}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}
