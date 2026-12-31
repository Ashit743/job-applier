export const IST_OFFSET_MS = 5.5 * 60 * 60 * 1000;

const SHORT_DATE_FMT = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
});

const SHORT_DATE_NO_YEAR_FMT = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
});

const TIME_FMT = new Intl.DateTimeFormat('en-US', {
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});

function parseValidDate(raw?: string | null): Date | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const d = new Date(trimmed);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatShortDate(raw?: string | null): string {
  const d = parseValidDate(raw);
  if (!d) return '';
  return SHORT_DATE_FMT.format(d);
}

export function formatCompactDate(raw?: string | null): string {
  const d = parseValidDate(raw);
  if (!d) return '';
  return d.getFullYear() === new Date().getFullYear()
    ? SHORT_DATE_NO_YEAR_FMT.format(d)
    : SHORT_DATE_FMT.format(d);
}

export function getIstDateInputPlusDays(days: number): string {
  const target = new Date(Date.now() + IST_OFFSET_MS + days * 86_400_000);
  const yyyy = target.getUTCFullYear();
  const mm = String(target.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(target.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

export function getIstFollowUpIsoPlusDays(days: number): string {
  return `${getIstDateInputPlusDays(days)}T09:00:00+05:30`;
}

export function formatAge(raw?: string | null): string {
  const d = parseValidDate(raw);
  if (!d) return '';
  const diffMs = Date.now() - d.getTime();
  const days = Math.max(0, Math.floor(diffMs / 86_400_000));
  if (days < 1) return '0d';
  if (days < 14) return `${days}d`;
  if (days < 60) return `${Math.floor(days / 7)}w`;
  if (days < 365) return `${Math.floor(days / 30)}mo`;
  return `${Math.floor(days / 365)}y`;
}

export function formatDateTimeLocal(raw?: string | null): string {
  const d = parseValidDate(raw);
  if (!d) return '';
  return `${SHORT_DATE_FMT.format(d)} · ${TIME_FMT.format(d)}`;
}

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export function toIstFollowUpIso(dateStr: string): string | null {
  if (!dateStr) return null;
  const trimmed = dateStr.trim();
  const match = ISO_DATE_RE.exec(trimmed);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const check = new Date(Date.UTC(year, month - 1, day));
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day
  ) {
    return null;
  }
  return `${trimmed}T09:00:00+05:30`;
}
