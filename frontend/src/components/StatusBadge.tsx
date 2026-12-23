import type { AtsType, JobStatus } from '../types';

const STATUS_STYLE: Record<JobStatus, { bg: string; color: string }> = {
  discovered: { bg: '#f1f5f9', color: '#475569' },
  shortlisted: { bg: '#e0e7ff', color: '#3730a3' },
  tailored: { bg: '#ede9fe', color: '#5b21b6' },
  applied: { bg: '#dbeafe', color: '#1e40af' },
  assessment: { bg: '#fef3c7', color: '#92400e' },
  screening: { bg: '#cffafe', color: '#155e75' },
  interview: { bg: '#d1fae5', color: '#065f46' },
  offer: { bg: '#bbf7d0', color: '#14532d' },
  rejected: { bg: '#fee2e2', color: '#991b1b' },
  ghosted: { bg: '#e5e7eb', color: '#374151' },
  withdrawn: { bg: '#f3f4f6', color: '#6b7280' },
  skipped: { bg: '#f3f4f6', color: '#9ca3af' },
};

const ATS_STYLE: Record<AtsType, { bg: string; color: string; label: string }> = {
  greenhouse: { bg: '#ecfdf5', color: '#047857', label: 'Greenhouse' },
  lever: { bg: '#f0f9ff', color: '#0369a1', label: 'Lever' },
  ashby: { bg: '#f5f3ff', color: '#6d28d9', label: 'Ashby' },
  smartrecruiters: { bg: '#ecfeff', color: '#0e7490', label: 'SmartRecruiters' },
  workable: { bg: '#f0fdf4', color: '#15803d', label: 'Workable' },
  recruitee: { bg: '#faf5ff', color: '#7e22ce', label: 'Recruitee' },
  workday: { bg: '#eff6ff', color: '#1d4ed8', label: 'Workday' },
  icims: { bg: '#f8fafc', color: '#334155', label: 'iCIMS' },
  linkedin: { bg: '#e0f2fe', color: '#075985', label: 'LinkedIn' },
  indeed: { bg: '#eef2ff', color: '#3730a3', label: 'Indeed' },
  instahyre: { bg: '#fff1f2', color: '#be123c', label: 'Instahyre' },
  naukri: { bg: '#eff6ff', color: '#1e40af', label: 'Naukri' },
  wellfound: { bg: '#fef2f2', color: '#991b1b', label: 'Wellfound' },
  cutshort: { bg: '#fff7ed', color: '#c2410c', label: 'Cutshort' },
  custom: { bg: '#f1f5f9', color: '#475569', label: 'Custom' },
};

export function StatusBadge({ status }: { status: JobStatus }) {
  const s = STATUS_STYLE[status] || STATUS_STYLE.discovered;
  return (
    <span className="badge badge-status" data-kind={status} style={{ background: s.bg, color: s.color }}>
      {status}
    </span>
  );
}

export function AtsBadge({ ats }: { ats: AtsType }) {
  const a = ATS_STYLE[ats] || ATS_STYLE.custom;
  return (
    <span className="badge badge-ats" data-kind={ats} style={{ background: a.bg, color: a.color }}>
      {a.label}
    </span>
  );
}

export function ScorePill({ score, blocked }: { score: number; blocked?: boolean }) {
  const cls = blocked ? 'score-blocked' : score >= 75 ? 'score-high' : score >= 45 ? 'score-mid' : 'score-low';
  return <span className={`score-pill ${cls}`}>{blocked ? 'Blocked' : `${score}%`}</span>;
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}
