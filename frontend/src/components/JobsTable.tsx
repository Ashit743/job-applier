import { Fragment, memo, useMemo } from 'react';
import { ExternalLink, Star, X } from 'lucide-react';
import { JOB_STATUSES, type Job, type JobStatus } from '../types';
import { safeHttpUrl } from '../utils/urls';
import { formatAge } from '../utils/dates';
import { getAtsLabel, getScoreBadgeStyle, getStatusMeta } from '../utils/jobMeta';
import { getJobJdLength, isFreshDays, isGoTrackJob, isVerifiedTier, isVisibleAiMismatch } from '../utils/jobFilters';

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

function compactLocation(location: string, workMode: string): string {
  const mode = workMode && workMode !== 'unknown' ? workMode.charAt(0).toUpperCase() + workMode.slice(1) : '';
  const isBlr = /bengaluru|bangalore|\bblr\b/i.test(location || '');
  if (isBlr && mode) return `BLR · ${mode}`;
  if (isBlr) return 'BLR';
  if (mode) return mode;
  return location || '—';
}

function pickPrioritySignal(
  job: Job,
  jdLen: number,
  isDiscovered: boolean,
): { label: string; style: React.CSSProperties; title?: string } | null {
  if (job.listing_closed) {
    return {
      label: 'Listing Closed',
      style: { background: 'var(--danger-soft)', color: 'var(--danger)' },
      title: `Posting marked closed (missed ${job.missed_sync_count ?? 0} feed sync(s) or failed liveness recheck).`,
    };
  }
  if (job.is_active === false) {
    return {
      label: 'Closed',
      style: { background: 'var(--surface-alt)', color: 'var(--text-subtle)' },
    };
  }
  if (isGoTrackJob(job)) {
    return {
      label: 'Go Track',
      style: { background: 'var(--info-soft)', color: 'var(--info)' },
      title: 'Preserved in Go / Future Track',
    };
  }
  if (isVisibleAiMismatch(job)) {
    return {
      label: 'Mismatch',
      style: { background: 'var(--danger-soft)', color: 'var(--danger)' },
      title: job.match_details?.ai_verdict?.verdict,
    };
  }
  if (jdLen < 300) {
    return {
      label: 'Needs JD',
      style: { background: 'var(--warning-soft)', color: 'var(--warning)' },
      title: 'Snippet <300 chars — fetch or paste full JD before verifying',
    };
  }
  if (job.match_details?.ai_verdict?.is_true_match) {
    return {
      label: 'AI Match',
      style: { background: 'var(--success-soft)', color: 'var(--success)' },
      title: job.match_details.ai_verdict.verdict,
    };
  }
  if (job.enrichment?.healthcare_edge) {
    return {
      label: 'Healthcare',
      style: { background: 'var(--success-soft)', color: 'var(--success)' },
      title: (job.enrichment.healthcare_terms || []).join(', '),
    };
  }
  if (isFreshDays(job, 3) && job.match_score >= 70 && isVerifiedTier(job) && isDiscovered) {
    return {
      label: 'Fresh Top',
      style: { background: 'var(--success-soft)', color: 'var(--success)' },
      title: 'Fresh strong match (≤3d)',
    };
  }
  if (job.enrichment?.evergreen_risk || job.enrichment?.freshness_flag === 'evergreen_60d_plus') {
    return {
      label: '60d+',
      style: { background: 'var(--warning-soft)', color: 'var(--warning)' },
      title: job.enrichment?.evergreen_reason || 'Posted >60 days ago',
    };
  }
  return null;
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
  const jdLen = getJobJdLength(job);
  const isShortlisted = job.status === 'shortlisted' || job.status === 'tailored';
  const isDiscovered = job.status === 'discovered';
  const md = job.match_details;
  const av = md?.ai_verdict;
  const chance = md?.acceptance_score ?? job.match_score;
  const chanceStyle = getScoreBadgeStyle(chance, md?.blocked);
  const applyUrl = safeHttpUrl(job.apply_url || job.canonical_url);
  const statusMeta = getStatusMeta(job.status);
  const signal = pickPrioritySignal(job, jdLen, isDiscovered);

  const compBand = job.enrichment?.comp_band_lpa || job.salary_text || '';
  const isJdComp = job.enrichment?.comp_source === 'jd_listed';
  const tierLabel =
    job.company_type === 'gcc'
      ? 'GCC'
      : job.company_type === 'established_product'
        ? 'Product'
        : job.company_type === 'service_suspect'
          ? 'Service?'
          : job.company_type === 'early_or_unverified'
            ? 'Unverified'
            : '';

  const metaParts: string[] = [job.company_name];
  if (tierLabel) metaParts.push(tierLabel);
  if (md?.min_yoe != null) metaParts.push(`${md.min_yoe}+y${md.min_yoe === 6 ? ' Stretch' : ''}`);
  if (job.enrichment?.notice_flag === 'immediate_30d') metaParts.push('≤30d?');

  const tooltipParts: string[] = [`Chance: ${chance}%`, `Fit: ${job.match_score}%`];
  if (av) tooltipParts.push(`AI: ${av.is_true_match ? 'Match' : 'Mismatch'} (${av.fit_score}%)`);
  if (md?.yoe_gap != null) tooltipParts.push(`YOE gap: ${md.yoe_gap > 0 ? `+${md.yoe_gap}y` : `${md.yoe_gap}y`}`);
  if (md?.acceptance_reasons?.length) tooltipParts.push(...md.acceptance_reasons);
  const tooltip = tooltipParts.join(' · ');

  return (
    <Fragment>
      <tr>
        <td>
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggleSelect(job.id)}
            aria-label={`Select ${job.title} at ${job.company_name}`}
          />
        </td>
        <td style={{ minWidth: 0, maxWidth: 480 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 8px' }}>
            <button
              type="button"
              className="rd-table-title-btn"
              onClick={() => onOpenJob(job.id)}
            >
              {job.title}
            </button>
            {/* Pill #1 (of max 3 per row): highest-priority signal */}
            {signal && (
              <span
                className="badge"
                title={signal.title}
                style={{ ...signal.style, fontSize: 'var(--text-xs)', padding: '2px 7px' }}
              >
                {signal.label}
              </span>
            )}
          </div>
          {/* Quiet dot-delimited plain-text metadata */}
          <div
            className="muted"
            style={{
              marginTop: 3,
              fontSize: 12,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
            }}
          >
            <span>{metaParts.join(' · ')}</span>
            {compBand && (
              <>
                {' · '}
                <span
                  style={
                    isJdComp
                      ? { color: 'var(--success)', fontWeight: 500 }
                      : { color: 'var(--text-subtle)', borderBottom: '1px dashed var(--border-control)' }
                  }
                  title={isJdComp ? 'Listed directly in JD' : 'Unverified static Bengaluru SDE-2 seed estimate'}
                >
                  {isJdComp ? compBand : `Seed Est. ${compBand}`}
                </span>
              </>
            )}
          </div>
        </td>
        <td className="muted" style={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>
          {getAtsLabel(job.ats_type)}
        </td>
        <td className="rd-col-hide-md" style={{ fontSize: 12.5, whiteSpace: 'nowrap', color: 'var(--text-muted)' }} title={job.location || ''}>
          {compactLocation(job.location, job.work_mode)}
        </td>
        <td>
          {/* Pill #2 (of max 3 per row): Chance score */}
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 2 }} title={tooltip}>
            <span className="badge tabular" style={{ ...chanceStyle, fontWeight: 600 }}>
              {md?.blocked ? 'Blocked' : `${chance}%`}
            </span>
            <span className="tabular muted" style={{ fontSize: 'var(--text-xs)' }}>
              Fit {job.match_score}%
            </span>
          </div>
        </td>
        <td className="rd-col-hide-md muted tabular" style={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>
          {formatAge(job.date_posted || job.discovered_at) || '—'}
        </td>
        <td>
          {/* Pill #3 (of max 3 per row): Status selector */}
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
            style={
              isDiscovered
                ? undefined
                : { background: statusMeta.softVar, color: statusMeta.colorVar, borderColor: 'transparent' }
            }
          >
            {JOB_STATUSES.map((s) => (
              <option key={s} value={s}>{getStatusMeta(s).label}</option>
            ))}
          </select>
        </td>
        <td>
          <div className="row-actions">
            <button
              type="button"
              className={`icon-btn star ${isShortlisted ? 'on' : ''}`}
              style={{ minWidth: 28, minHeight: 28 }}
              title={isShortlisted ? 'Remove shortlist' : 'Shortlist'}
              aria-label={isShortlisted ? `Remove shortlist for ${job.title}` : `Shortlist ${job.title}`}
              aria-pressed={isShortlisted}
              onClick={() => onMoveStatus(job.id, isShortlisted ? 'discovered' : 'shortlisted')}
            >
              <Star size={14} fill={isShortlisted ? 'currentColor' : 'none'} aria-hidden="true" />
            </button>
            <button
              type="button"
              className="icon-btn skip"
              style={{ minWidth: 28, minHeight: 28 }}
              title="Skip"
              aria-label={`Skip ${job.title} at ${job.company_name}`}
              onClick={() => onMoveStatus(job.id, 'skipped')}
            >
              <X size={14} aria-hidden="true" />
            </button>
            {applyUrl ? (
              <a
                href={applyUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="icon-btn"
                style={{ minWidth: 28, minHeight: 28 }}
                title="Open posting"
                aria-label={`Open posting for ${job.title}`}
              >
                <ExternalLink size={13} aria-hidden="true" />
              </a>
            ) : (
              <button
                type="button"
                className="icon-btn"
                style={{ minWidth: 28, minHeight: 28, opacity: 0.4 }}
                disabled
                title="No valid posting URL"
                aria-label={`No valid posting URL for ${job.title}`}
              >
                <ExternalLink size={13} aria-hidden="true" />
              </button>
            )}
          </div>
        </td>
      </tr>
      {expander && onExpandCompany && (
        <tr style={{ background: 'var(--surface-alt)' }}>
          <td colSpan={8} style={{ padding: '6px 14px', fontSize: 12 }}>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ fontSize: 12, minHeight: 28, padding: '2px 8px', color: 'var(--primary)' }}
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
            <th scope="col" style={{ width: 32 }}>
              <input
                type="checkbox"
                checked={allSelected}
                onChange={onToggleSelectAll}
                aria-label="Select all visible jobs"
              />
            </th>
            <th scope="col">Role &amp; Company</th>
            <th scope="col" style={{ width: 112 }}>Source</th>
            <th scope="col" className="rd-col-hide-md" style={{ width: 96 }}>Mode</th>
            <th scope="col" style={{ width: 92 }}>Chance</th>
            <th scope="col" className="rd-col-hide-md" style={{ width: 56 }}>Age</th>
            <th scope="col" style={{ width: 124 }}>Status</th>
            <th scope="col" style={{ width: 108 }}>Quick</th>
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
