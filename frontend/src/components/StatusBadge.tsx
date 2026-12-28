import type { AtsType, JobStatus } from '../types';
import { formatShortDate as formatShortDateUtil } from '../utils/dates';
import { getAtsLabel, getScoreTone, getStatusMeta } from '../utils/jobMeta';

export function StatusBadge({ status }: { status: JobStatus }) {
  const meta = getStatusMeta(status);
  return (
    <span className={meta.badgeClass} data-kind={status}>
      {meta.label}
    </span>
  );
}

export function AtsBadge({ ats, mono = false }: { ats: AtsType; mono?: boolean }) {
  return (
    <span
      className={mono ? 'badge rd-badge-ats-mono' : 'badge badge-ats'}
      data-kind={mono ? undefined : ats}
    >
      {getAtsLabel(ats)}
    </span>
  );
}

export function ScorePill({ score, blocked }: { score: number; blocked?: boolean }) {
  const cls = blocked ? 'score-blocked' : `score-${getScoreTone(score)}`;
  return <span className={`score-pill ${cls}`}>{blocked ? 'Blocked' : `${score}%`}</span>;
}

export function formatShortDate(iso: string | null | undefined): string {
  return formatShortDateUtil(iso) || '—';
}
