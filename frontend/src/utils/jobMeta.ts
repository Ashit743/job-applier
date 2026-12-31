export interface StatusMeta {
  label: string;
  badgeClass: string;
  colorVar: string;
  softVar: string;
}

const STATUS_META: Record<string, StatusMeta> = {
  discovered: {
    label: 'Discovered',
    badgeClass: 'badge badge-status status-discovered',
    colorVar: 'var(--status-discovered-fg)',
    softVar: 'var(--status-discovered-bg)',
  },
  shortlisted: {
    label: 'Shortlisted',
    badgeClass: 'badge badge-status status-shortlisted',
    colorVar: 'var(--status-shortlisted-fg)',
    softVar: 'var(--status-shortlisted-bg)',
  },
  tailored: {
    label: 'Tailored',
    badgeClass: 'badge badge-status status-tailored',
    colorVar: 'var(--status-tailored-fg)',
    softVar: 'var(--status-tailored-bg)',
  },
  referral_requested: {
    label: 'Asked for Referral',
    badgeClass: 'badge badge-status status-referral-requested',
    colorVar: 'var(--status-referral-requested-fg)',
    softVar: 'var(--status-referral-requested-bg)',
  },
  applied: {
    label: 'Applied',
    badgeClass: 'badge badge-status status-applied',
    colorVar: 'var(--status-applied-fg)',
    softVar: 'var(--status-applied-bg)',
  },
  assessment: {
    label: 'Assessment',
    badgeClass: 'badge badge-status status-assessment',
    colorVar: 'var(--status-assessment-fg)',
    softVar: 'var(--status-assessment-bg)',
  },
  screening: {
    label: 'Screening',
    badgeClass: 'badge badge-status status-screening',
    colorVar: 'var(--status-screening-fg)',
    softVar: 'var(--status-screening-bg)',
  },
  interview: {
    label: 'Interview',
    badgeClass: 'badge badge-status status-interview',
    colorVar: 'var(--status-interview-fg)',
    softVar: 'var(--status-interview-bg)',
  },
  offer: {
    label: 'Offer',
    badgeClass: 'badge badge-status status-offer',
    colorVar: 'var(--status-offer-fg)',
    softVar: 'var(--status-offer-bg)',
  },
  rejected: {
    label: 'Rejected',
    badgeClass: 'badge badge-status status-rejected',
    colorVar: 'var(--status-rejected-fg)',
    softVar: 'var(--status-rejected-bg)',
  },
  ghosted: {
    label: 'Ghosted',
    badgeClass: 'badge badge-status status-ghosted',
    colorVar: 'var(--status-ghosted-fg)',
    softVar: 'var(--status-ghosted-bg)',
  },
  withdrawn: {
    label: 'Withdrawn',
    badgeClass: 'badge badge-status status-withdrawn',
    colorVar: 'var(--status-withdrawn-fg)',
    softVar: 'var(--status-withdrawn-bg)',
  },
  skipped: {
    label: 'Skipped',
    badgeClass: 'badge badge-status status-skipped',
    colorVar: 'var(--status-skipped-fg)',
    softVar: 'var(--status-skipped-bg)',
  },
};

function toTitleCase(raw: string): string {
  return raw
    .trim()
    .split(/[_-\s]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(' ');
}

export function getStatusMeta(status: string): StatusMeta {
  const key = (status || '').trim().toLowerCase();
  const hit = STATUS_META[key];
  if (hit) return hit;
  return {
    label: key ? toTitleCase(key) : 'Discovered',
    badgeClass: 'badge badge-status status-discovered',
    colorVar: 'var(--status-discovered-fg)',
    softVar: 'var(--status-discovered-bg)',
  };
}

const ATS_LABELS: Record<string, string> = {
  greenhouse: 'Greenhouse',
  lever: 'Lever',
  ashby: 'Ashby',
  smartrecruiters: 'SmartRecruiters',
  workable: 'Workable',
  recruitee: 'Recruitee',
  workday: 'Workday',
  icims: 'iCIMS',
  linkedin: 'LinkedIn',
  indeed: 'Indeed',
  instahyre: 'Instahyre',
  naukri: 'Naukri',
  wellfound: 'Wellfound',
  cutshort: 'Cutshort',
  gmail_alert: 'Gmail Alert',
  jibe_official: 'Jibe Official',
  jsearch: 'JSearch',
  serpapi_gjobs: 'Google Jobs',
  serpapi_workday: 'Workday X-Ray',
  direct_ats: 'Direct ATS',
  company_career: 'Careers Page',
  manual: 'Manual',
  custom: 'Custom',
};

export function getAtsLabel(ats?: string | null): string {
  const key = (ats || '').trim().toLowerCase();
  if (!key) return 'Custom';
  return ATS_LABELS[key] ?? toTitleCase(key);
}

export function getScoreTone(score?: number | null): 'high' | 'mid' | 'low' {
  if (typeof score !== 'number' || !Number.isFinite(score)) return 'low';
  if (score >= 70) return 'high';
  if (score >= 55) return 'mid';
  return 'low';
}

export function getScoreBadgeStyle(
  score?: number | null,
  blocked = false,
): { background: string; color: string } {
  if (blocked) {
    return { background: 'var(--danger-soft)', color: 'var(--danger)' };
  }
  const tone = getScoreTone(score);
  if (tone === 'high') {
    return { background: 'var(--success-soft)', color: 'var(--success)' };
  }
  if (tone === 'mid') {
    return { background: 'var(--warning-soft)', color: 'var(--warning)' };
  }
  return { background: 'var(--surface-alt)', color: 'var(--text-muted)' };
}

const BOARD_HEALTH_LABELS: Record<string, string> = {
  healthy: 'Healthy',
  new: 'New',
  empty: 'Empty',
  error: 'Error',
  cooldown: 'Cooldown',
  slug_404: '404 Not Found',
  ok_zero_blr: 'No BLR roles',
  rate_limited_429: 'Rate-limited',
  blocked_403: 'Blocked (403)',
  timeout_error: 'Timeout',
  dns_error: 'DNS error',
  parse_error: 'Parse error',
};

export function formatBoardHealth(code?: string | null): string {
  const key = (code || '').trim().toLowerCase();
  if (!key) return '';
  return BOARD_HEALTH_LABELS[key] ?? toTitleCase(key);
}

export function companyInitials(name?: string | null): string {
  const parts = (name || '')
    .replace(/[^a-zA-Z0-9\s]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return '?';
}

const NAMED_ENTITIES: Record<string, string> = {
  nbsp: ' ',
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  ndash: '–',
  mdash: '—',
  lsquo: '‘',
  rsquo: '’',
  ldquo: '“',
  rdquo: '”',
  bull: '•',
  hellip: '…',
  copy: '©',
  reg: '®',
  trade: '™',
  times: '×',
  deg: '°',
  plusmn: '±',
};

export function decodeHtmlEntities(text: string): string {
  if (!text) return '';
  return text
    .replace(/&([a-zA-Z]+);/g, (match, name: string) => {
      const replacement = NAMED_ENTITIES[name.toLowerCase()];
      return replacement !== undefined ? replacement : match;
    })
    .replace(/&#x([0-9a-fA-F]+);/g, (_m, hex: string) => {
      const code = parseInt(hex, 16);
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff ? String.fromCodePoint(code) : '';
    })
    .replace(/&#([0-9]+);/g, (_m, dec: string) => {
      const code = parseInt(dec, 10);
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff ? String.fromCodePoint(code) : '';
    });
}

function stripUnsafeBlocks(text: string): string {
  return text
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, ' ');
}

export function normalizeJdToParagraphs(raw: string): string[] {
  if (!raw || !raw.trim()) return [];
  let text = stripUnsafeBlocks(raw);
  text = decodeHtmlEntities(text);
  // Re-strip in case HTML entities encoded executable/style markup.
  text = stripUnsafeBlocks(text);
  // Convert known HTML markup to readable line breaks & bullets without stripping `<300` or type generics.
  text = text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<li\b[^>]*>/gi, '\n• ')
    .replace(/<\/(?:p|div|li|h[1-6]|tr|section|article|ul|ol)>/gi, '\n\n')
    .replace(
      /<\/?(?:p|div|ul|ol|h[1-6]|table|thead|tbody|tr|td|th|strong|em|b|i|u|s|span|a|section|article|header|footer|small|sup|sub|blockquote|hr|img|svg|meta|link)\b[^>]*>/gi,
      '',
    );
  text = text
    .replace(/\u00a0/g, ' ')
    .replace(/\r\n?/g, '\n')
    .replace(/[ \t]+/g, ' ')
    .replace(/ *\n */g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return text
    .split(/\n{2,}/)
    .map((p) => p.trim())
    .filter(Boolean);
}
