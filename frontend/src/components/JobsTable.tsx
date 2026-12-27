import { Fragment, memo, useMemo } from 'react';
import { ExternalLink, Star, X } from 'lucide-react';
import { JOB_STATUSES, type Job, type JobStatus } from '../types';
import { safeHttpUrl } from '../utils/urls';
import { formatAge } from '../utils/dates';
import { getScoreTone } from '../utils/jobMeta';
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

function compactLocation(location: string, workMode: string): string {
  const mode = workMode && workMode !== 'unknown' ? workMode.charAt(0).toUpperCase() + workMode.slice(1) : '';
  const isBlr = /bengaluru|bangalore|\bblr\b/i.test(location || '');
  if (isBlr && mode) return `BLR · ${mode}`;
  if (isBlr) return 'BLR';
  if (mode) return mode;
  return location || '—';
}

function getScoreBadgeColors(score: number): { background: string; color: string } {
  const tone = getScoreTone(score);
  if (tone === 'high') return { background: 'var(--success-soft)', color: 'var(--success)' };
  if (tone === 'mid') return { background: 'var(--warning-soft)', color: 'var(--warning)' };
  return { background: 'var(--danger-soft)', color: 'var(--danger)' };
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
  const md = job.match_details;
  const av = md?.ai_verdict;
  const acc = md?.acceptance_score ?? job.match_score;
  const accStyle = getScoreBadgeColors(acc);
  const freshnessText = job.enrichment?.freshness_flag
    ? job.enrichment.freshness_flag.replace(/_/g, ' ')
    : formatAge(job.date_posted || job.discovered_at);

  const tooltipParts: string[] = [
    `Best Chance: ${acc}%`,
    `Rule: ${md?.rule_score ?? job.match_score}%`,
  ];
  if (md?.rule_score != null && md.rule_score !== job.match_score) {
    tooltipParts.push(`Fit: ${job.match_score}%`);
  }
  if (av) {
    tooltipParts.push(
      `AI: ${av.is_true_match ? 'Match' : 'Mismatch'} (${av.fit_score}%${av.confidence ? ` · ${av.confidence}` : ''})`,
    );
  }
  tooltipParts.push(`Freshness: ${freshnessText}`);
  if (md?.yoe_gap != null) {
    tooltipParts.push(`YOE gap: ${md.yoe_gap > 0 ? `+${md.yoe_gap}y` : `${md.yoe_gap}y`}`);
  }
  if (md?.embedding_sim != null) {
    tooltipParts.push(`Resume sim: ${Math.round(md.embedding_sim * 100)}%`);
  }
  if (md?.acceptance_reasons?.length) {
    tooltipParts.push(...md.acceptance_reasons);
  }
  const tooltip = tooltipParts.join(' • ');

  const isFresh = isFreshDays(job, 3);
  const isGoodFresh = job.match_score >= 70 && av?.is_true_match !== false && isVerifiedTier(job);
  const isGo = isGoTrackJob(job);
  const applyUrl = safeHttpUrl(job.apply_url || job.canonical_url);

  const compText = job.enrichment?.comp_band_lpa
    ? job.enrichment.comp_source === 'jd_listed'
      ? job.enrichment.comp_band_lpa
      : `Est. ${job.enrichment.comp_band_lpa}`
    : job.salary_text || '';

  const aiBadge = (() => {
    if (!av) {
      const isThin = jdLen < 300;
      const isEligible = job.status === 'discovered' && job.is_active !== false && job.company_type !== 'service';
      if (!isEligible) return null;
      return (
        <span
          className="badge"
          style={{ background: 'var(--surface-alt)', color: 'var(--text-subtle)', fontSize: 10, flexShrink: 0 }}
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
          style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10, flexShrink: 0 }}
          title={av.verdict}
        >
          AI: Mismatch{av.verification_basis === 'stub_metadata' ? ' · Title' : ''}
        </span>
      );
    }
    return (
      <span
        className="badge"
        style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10, flexShrink: 0 }}
        title={av.verdict}
      >
        AI: Match{av.verification_basis === 'stub_metadata' ? ' · Title' : ''}
      </span>
    );
  })();

  const metaTitle = [job.company_name, job.company_type, compText].filter(Boolean).join(' · ');

  return (
    <Fragment>
      <tr className="clickable" onClick={() => onOpenJob(job.id)}>
        <td onClick={(e) => e.stopPropagation()}>
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggleSelect(job.id)}
            aria-label={`Select ${job.title} at ${job.company_name}`}
          />
        </td>
        <td style={{ minWidth: 0, maxWidth: 480 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 6px', fontWeight: 600, color: 'var(--text)', lineHeight: 1.35 }}>
            <span>{job.title}</span>
            {isFresh && isGoodFresh && isDiscovered ? (
              <span
                className="badge"
                style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10 }}
                title="Fresh top match (≤3d) · Best apply window in India: 9:00–10:30 AM IST"
              >
                Fresh · Top
              </span>
            ) : isFresh ? (
              <span className="badge" style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)', fontSize: 10 }}>
                Fresh
              </span>
            ) : null}
            {isGo && (
              <span
                className="badge"
                style={{ background: 'var(--info-soft)', color: 'var(--info)', fontSize: 10 }}
                title="Preserved in Go / Future Track"
              >
                Go · Learn
              </span>
            )}
            {(job.enrichment?.evergreen_risk || job.enrichment?.freshness_flag === 'evergreen_60d_plus') && (
              <span
                className="badge"
                style={{ background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }}
                title={job.enrichment?.evergreen_reason || 'Posted >60 days ago — may be evergreen/slow-moving'}
              >
                {job.enrichment?.evergreen_risk ? 'Evergreen' : '60d+'}
              </span>
            )}
            {(job.enrichment?.jd_completeness === 'short' || (!job.enrichment?.jd_completeness && jdLen < 300)) && (
              <span
                className="badge"
                style={{ background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }}
                title="Snippet <300 chars — fetch or paste full JD before verifying"
              >
                Short JD
              </span>
            )}
            {job.enrichment?.healthcare_edge && (
              <span
                className="badge"
                style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10 }}
                title={`Matches your Healthcare/Pharma domain edge: ${(job.enrichment.healthcare_terms || []).join(', ')}`}
              >
                Healthcare Edge
              </span>
            )}
            {job.enrichment?.notice_flag === 'immediate_30d' && (
              <span
                className="badge"
                style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10 }}
                title="JD asks for immediate / ≤30d joiner"
              >
                ≤30d?
              </span>
            )}
            {job.listing_closed && (
              <span
                className="badge"
                style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10 }}
                title={`Posting marked closed (missed ${job.missed_sync_count ?? 0} feed sync(s) or failed liveness recheck).`}
              >
                Listing Closed
              </span>
            )}
            {job.is_active === false && !job.listing_closed && (
              <span className="badge" style={{ background: 'var(--surface-alt)', color: 'var(--text-subtle)', fontSize: 10 }}>
                Closed
              </span>
            )}
            {job.company_type === 'service_suspect' && (
              <span className="badge" style={{ background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 10 }} title={job.company_type_reason}>
                Service?
              </span>
            )}
          </div>
          {/* Single non-wrapping metadata line so AI: Match never wraps to a 3rd row */}
          <div
            title={metaTitle}
            style={{
              marginTop: 4,
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              flexWrap: 'nowrap',
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              fontSize: 12,
              color: 'var(--text-muted)',
              minWidth: 0,
            }}
          >
            <span
              style={{
                fontWeight: 500,
                color: 'var(--text)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                minWidth: 0,
                flexShrink: 1,
              }}
            >
              {job.company_name}
            </span>
            {job.company_type === 'gcc' && (
              <span style={{ color: 'var(--primary)', fontSize: 11, fontWeight: 600, flexShrink: 0 }}>GCC</span>
            )}
            {job.company_type === 'established_product' && (
              <span style={{ color: 'var(--success)', fontSize: 11, fontWeight: 600, flexShrink: 0 }}>Product</span>
            )}
            {job.company_type === 'early_or_unverified' && (
              <span style={{ color: 'var(--text-subtle)', fontSize: 11, flexShrink: 0 }}>Unverified</span>
            )}
            {job.match_details?.min_yoe != null && (
              <span
                style={{
                  fontSize: 11,
                  color:
                    job.match_details.min_yoe >= 7
                      ? 'var(--danger)'
                      : job.match_details.min_yoe === 6
                        ? 'var(--warning)'
                        : 'var(--text-muted)',
                  fontWeight: job.match_details.min_yoe >= 6 ? 600 : 400,
                  flexShrink: 0,
                }}
              >
                {job.match_details.min_yoe}+y{job.match_details.min_yoe === 6 ? ' Stretch' : ''}
              </span>
            )}
            {compText && (
              <span
                style={{
                  fontSize: 11.5,
                  color: job.enrichment?.est_25l_plus ? 'var(--success)' : 'var(--text-muted)',
                  fontWeight: 500,
                  flexShrink: 0,
                }}
                title={job.enrichment?.comp_source === 'jd_listed' ? 'Listed in JD' : 'Curated Bengaluru SDE-2 benchmark estimate'}
              >
                {compText}
              </span>
            )}
            {aiBadge}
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
              Fit {job.match_score}%{av?.is_true_match ? ' · AI' : ''}
            </span>
          </div>
        </td>
        <td className="muted tabular" style={{ fontSize: 12.5, whiteSpace: 'nowrap' }}>
          {formatAge(job.date_posted || job.discovered_at)}
        </td>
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
              style={{ minWidth: 28, minHeight: 28 }}
              title={isShortlisted ? 'Remove shortlist' : 'Shortlist'}
              aria-label={isShortlisted ? `Remove shortlist for ${job.title}` : `Shortlist ${job.title}`}
              aria-pressed={isShortlisted}
              onClick={() => onMoveStatus(job.id, isShortlisted ? 'discovered' : 'shortlisted')}
            >
              <Star size={14} fill={isShortlisted ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className="icon-btn skip"
              style={{ minWidth: 28, minHeight: 28 }}
              title="Skip"
              aria-label={`Skip ${job.title} at ${job.company_name}`}
              onClick={() => onMoveStatus(job.id, 'skipped')}
            >
              <X size={14} />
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
                <ExternalLink size={13} />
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
                <ExternalLink size={13} />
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
            <th style={{ width: 32 }}>
              <input
                type="checkbox"
                checked={allSelected}
                onChange={onToggleSelectAll}
                aria-label="Select all visible jobs"
              />
            </th>
            <th>Role &amp; Company</th>
            <th style={{ width: 108 }}>Source</th>
            <th style={{ width: 92 }}>Mode</th>
            <th style={{ width: 88 }}>Chance</th>
            <th style={{ width: 52 }}>Age</th>
            <th style={{ width: 112 }}>Status</th>
            <th style={{ width: 108 }}>Quick</th>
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
