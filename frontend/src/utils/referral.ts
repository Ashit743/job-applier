import type { Job } from '../types';
import { buildReferralSearchUrl, safeHttpUrl } from './urls';

export function buildReferralDmTemplate(job: Pick<Job, 'title' | 'company_name'>): string {
  const company = (job.company_name || 'your team').trim();
  const title = (job.title || 'the software engineering role').trim();
  return `Hi! I noticed the ${title} opening at ${company} in Bengaluru and it aligns closely with my backend/full-stack experience. Would you be open to referring me? Happy to share my resume and the job link — thanks!`;
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through to textarea fallback
    }
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

export function openReferralSearch(job: Pick<Job, 'company_name' | 'enrichment'>): string | null {
  const url = safeHttpUrl(
    buildReferralSearchUrl(job.company_name, job.enrichment?.referral_search_url),
  );
  if (url) {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
  return url;
}
