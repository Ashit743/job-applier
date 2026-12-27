export function safeHttpUrl(raw?: string | null): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001F\u007F]/.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

const EMAIL_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/;

export function safeMailtoHref(raw?: string | null): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  // Block CR/LF, percent-encoded newlines, and query/header delimiters to prevent mailto header injection.
  if (/[\r\n\u0000-\u001F\u007F?&;,]/.test(trimmed) || /%0[ad]/i.test(trimmed)) {
    return null;
  }
  const address = /^mailto:/i.test(trimmed) ? trimmed.slice(7).trim() : trimmed;
  if (!address || address.length > 254 || !EMAIL_RE.test(address)) {
    return null;
  }
  return `mailto:${address}`;
}

export function buildReferralSearchUrl(companyName: string, customUrl?: string | null): string {
  const safeCustom = safeHttpUrl(customUrl);
  if (safeCustom) {
    return safeCustom;
  }
  const cleanCompany = (companyName || '').replace(/"/g, '').trim();
  const query = cleanCompany
    ? `"${cleanCompany}" Bengaluru ("Software Engineer" OR "Engineering Manager")`
    : 'Bengaluru ("Software Engineer" OR "Engineering Manager")';
  return `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(query)}&origin=SWITCH_SEARCH_VERTICAL`;
}
