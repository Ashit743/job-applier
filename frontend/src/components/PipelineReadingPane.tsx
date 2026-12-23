import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Check,
  ExternalLink,
  FileText,
  PanelRightOpen,
  RefreshCw,
  Sparkles,
  Star,
  UserPlus,
  Users,
  X,
} from 'lucide-react';
import { ApiError, api } from '../api';
import type { Contact, Job, JobDetail, JobStatus, ResumeVariant } from '../types';
import { isGoTrackJob } from '../utils/jobFilters';
import { AtsBadge, StatusBadge, formatShortDate } from './StatusBadge';

export function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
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

export function buildReferralSearchUrl(companyName: string, existing?: string | null): string {
  const safeExisting = safeHttpUrl(existing);
  if (safeExisting) {
    try {
      const host = new URL(safeExisting).hostname.toLowerCase();
      if (host === 'linkedin.com' || host.endsWith('.linkedin.com')) {
        return safeExisting;
      }
    } catch {
      // fall through to generated URL
    }
  }
  const cleanCompany = (companyName || '').replace(/"/g, '').trim();
  const query = cleanCompany
    ? `"${cleanCompany}" Bengaluru ("Software Engineer" OR "Engineering Manager")`
    : 'Bengaluru ("Software Engineer" OR "Engineering Manager")';
  return `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(query)}&origin=SWITCH_SEARCH_VERTICAL`;
}

function decodeHtmlEntities(input: string): string {
  return input
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#x([0-9a-fA-F]+);/g, (_m, hex: string) => {
      const code = parseInt(hex, 16);
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff ? String.fromCodePoint(code) : '';
    })
    .replace(/&#([0-9]+);/g, (_m, dec: string) => {
      const code = parseInt(dec, 10);
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff ? String.fromCodePoint(code) : '';
    });
}

function normalizeJdToParagraphs(raw: string | undefined): string[] {
  if (!raw || !raw.trim()) return [];
  let text = decodeHtmlEntities(raw);
  // Convert known HTML block markup into readable line breaks without stripping non-HTML `<...>` like `<300` or generics.
  text = text
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<li\b[^>]*>/gi, '\n• ')
    .replace(/<\/(?:p|div|li|h[1-6]|tr|section|article|ul|ol)>/gi, '\n\n')
    .replace(/<\/?(?:p|div|ul|ol|h[1-6]|table|thead|tbody|tr|td|th|strong|em|b|i|u|s|span|a|section|article|header|footer|small|sup|sub|blockquote|hr)\b[^>]*>/gi, '');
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

function escapeRegExp(token: string): string {
  return token.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function buildSkillHighlightRegex(skills: string[]): RegExp | null {
  const seen = new Set<string>();
  const cleaned: string[] = [];
  for (const s of skills) {
    const t = (s || '').trim();
    if (t.length < 2) continue;
    const key = t.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    cleaned.push(t);
  }
  if (cleaned.length === 0) return null;
  // Longest first prevents partial matches (e.g. "Spring" masking "Spring Boot").
  cleaned.sort((a, b) => b.length - a.length);
  const capped = cleaned.slice(0, 30);
  const alternation = capped.map(escapeRegExp).join('|');
  try {
    return new RegExp(`(?<![A-Za-z0-9_])(${alternation})(?![A-Za-z0-9_])`, 'gi');
  } catch {
    return null;
  }
}

function renderHighlightedText(text: string, regex: RegExp | null, keyPrefix: string): React.ReactNode {
  if (!regex) return text;
  const parts = text.split(regex);
  if (parts.length <= 1) return text;
  return parts.map((part, idx) =>
    idx % 2 === 1 ? (
      <mark key={`${keyPrefix}-${idx}`} className="rd-jd-mark">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

function pickRecommendedResume(resumes: ResumeVariant[], bestStory?: string): ResumeVariant | null {
  if (resumes.length === 0) return null;
  if (bestStory && bestStory.trim()) {
    const storyTokens = bestStory
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter((t) => t.length >= 3);
    let best: ResumeVariant | null = null;
    let bestScore = 0;
    for (const r of resumes) {
      const hay = `${r.name} ${r.role_focus}`.toLowerCase();
      let score = 0;
      for (const tok of storyTokens) {
        if (hay.includes(tok)) score += 1;
      }
      if (score > bestScore) {
        bestScore = score;
        best = r;
      }
    }
    if (best && bestScore > 0) return best;
  }
  return resumes.find((r) => r.is_default) ?? null;
}

function scoreTone(score: number): { color: string; bg: string } {
  if (score >= 75) return { color: 'var(--success)', bg: 'var(--success-soft)' };
  if (score >= 55) return { color: 'var(--warning)', bg: 'var(--warning-soft)' };
  return { color: 'var(--danger)', bg: 'var(--danger-soft)' };
}

function safeMailtoHref(email: string): string | null {
  const clean = (email || '').trim();
  if (!clean || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean)) return null;
  return `mailto:${clean}`;
}

export function PipelineReadingPane({
  jobId,
  summaryJob = null,
  resumes,
  contacts,
  onOpenFullDrawer,
  onRequestMarkApplied,
  onQuickStatus,
  onAdvanceNext,
  onChanged,
  notify,
}: {
  jobId: number | null;
  summaryJob?: Job | null;
  resumes: ResumeVariant[];
  contacts: Contact[];
  onOpenFullDrawer: (id: number) => void;
  onRequestMarkApplied: (job: Job) => void;
  onQuickStatus: (job: Job, status: JobStatus) => Promise<void>;
  onAdvanceNext: () => void;
  onChanged: () => void;
  notify: (msg: string, isError?: boolean) => void;
}) {
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [verifyingAi, setVerifyingAi] = useState(false);
  const [enrichingJd, setEnrichingJd] = useState(false);
  const [statusBusy, setStatusBusy] = useState(false);

  const [showPasteJd, setShowPasteJd] = useState(false);
  const [pastedJd, setPastedJd] = useState('');
  const [savingJd, setSavingJd] = useState(false);

  const [showAddRef, setShowAddRef] = useState(false);
  const [refName, setRefName] = useState('');
  const [refRole, setRefRole] = useState('');
  const [refLinkedin, setRefLinkedin] = useState('');
  const [savingRef, setSavingRef] = useState(false);

  const requestSeqRef = useRef(0);
  const latestJobIdRef = useRef<number | null>(jobId);
  latestJobIdRef.current = jobId;

  const fetchDetail = useCallback(async (targetId: number) => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    setLoadError(null);
    try {
      const data = await api.getJob(targetId);
      if (seq !== requestSeqRef.current) return;
      setDetail(data);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      const msg = err instanceof Error ? err.message : 'Failed to load job details';
      setLoadError(msg);
      notify(msg, true);
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    setShowPasteJd(false);
    setPastedJd('');
    setShowAddRef(false);
    setRefName('');
    setRefRole('');
    setRefLinkedin('');
    setLoadError(null);
    if (jobId === null) {
      requestSeqRef.current += 1;
      setDetail(null);
      setLoading(false);
      return;
    }
    fetchDetail(jobId);
  }, [jobId, fetchDetail]);

  // Never display stale JD/intelligence from a previously selected job during rapid J/K triage.
  const activeDetail = jobId !== null && detail && detail.id === jobId ? detail : null;
  const headerJob: Job | null = activeDetail ?? (jobId !== null && summaryJob && summaryJob.id === jobId ? summaryJob : null);

  const rawJdText = activeDetail?.jd_raw || '';
  const rawJdLen = rawJdText.trim().length;
  const isThinJd = activeDetail !== null && rawJdLen < 300;

  const matchedSkills = useMemo(
    () => (activeDetail?.match_details?.matched_skills || headerJob?.match_details?.matched_skills || []),
    [activeDetail, headerJob],
  );
  const missingSkills = useMemo(
    () => (activeDetail?.match_details?.missing_skills || headerJob?.match_details?.missing_skills || []),
    [activeDetail, headerJob],
  );

  const skillRegex = useMemo(() => buildSkillHighlightRegex(matchedSkills), [matchedSkills]);
  const jdParagraphs = useMemo(() => normalizeJdToParagraphs(rawJdText), [rawJdText]);

  const companyReferrers = useMemo(() => {
    const companyKey = (headerJob?.company_name || '').trim().toLowerCase();
    const byId = new Map<number, Contact>();
    if (companyKey) {
      for (const c of contacts) {
        if ((c.company_name || '').trim().toLowerCase() === companyKey) {
          byId.set(c.id, c);
        }
      }
    }
    if (activeDetail?.contacts) {
      for (const c of activeDetail.contacts) {
        byId.set(c.id, c);
      }
    }
    return Array.from(byId.values());
  }, [contacts, activeDetail, headerJob?.company_name]);

  const recommendedResume = useMemo(
    () => pickRecommendedResume(resumes, headerJob?.enrichment?.best_resume_story),
    [resumes, headerJob?.enrichment?.best_resume_story],
  );

  if (jobId === null) {
    return (
      <div className="rd-empty">
        <FileText size={26} style={{ opacity: 0.45, marginBottom: 8 }} />
        <div>Select a role from the queue to inspect the full JD, match reasoning, and referrers.</div>
      </div>
    );
  }

  const chance = headerJob ? (headerJob.match_details?.acceptance_score ?? headerJob.match_score) : 0;
  const chanceTone = scoreTone(chance);
  const applyUrl = headerJob ? safeHttpUrl(headerJob.apply_url || headerJob.canonical_url) : null;
  const referralUrl = headerJob ? buildReferralSearchUrl(headerJob.company_name, headerJob.enrichment?.referral_search_url) : null;
  const isShortlisted = headerJob?.status === 'shortlisted' || headerJob?.status === 'tailored';
  const isApplied = headerJob?.status === 'applied';
  const aiVerdict = headerJob?.match_details?.ai_verdict ?? null;
  const isGo = headerJob ? isGoTrackJob(headerJob) : false;
  const isClosed = headerJob?.is_active === false;
  const isThinNonDirect = Boolean(activeDetail && rawJdLen < 300 && activeDetail.primary_apply_kind !== 'direct_ats');
  const minYoe = aiVerdict?.min_yoe ?? headerJob?.match_details?.min_yoe ?? null;

  const handleShortlist = async () => {
    const target = activeDetail ?? headerJob;
    if (!target || statusBusy) return;
    setStatusBusy(true);
    try {
      await onQuickStatus(target, isShortlisted ? 'discovered' : 'shortlisted');
      if (latestJobIdRef.current === target.id) fetchDetail(target.id);
    } finally {
      setStatusBusy(false);
    }
  };

  const handleSkip = async () => {
    const target = activeDetail ?? headerJob;
    if (!target || statusBusy) return;
    setStatusBusy(true);
    try {
      await onQuickStatus(target, 'skipped');
      onAdvanceNext();
    } finally {
      setStatusBusy(false);
    }
  };

  const handleVerifyAi = async () => {
    if (!activeDetail || verifyingAi) return;
    setVerifyingAi(true);
    try {
      const res = await api.verifyJobAi(activeDetail.id);
      const ok = Boolean(res.verdict?.is_true_match);
      notify(ok ? `Gemini verified MATCH (${res.match_score}%).` : `Gemini flagged MISMATCH (${res.match_score}%).`, !ok);
      if (latestJobIdRef.current === activeDetail.id) await fetchDetail(activeDetail.id);
      onChanged();
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        notify(err.message || 'Official URL returned 404 — job marked closed.', false);
        if (latestJobIdRef.current === activeDetail.id) await fetchDetail(activeDetail.id);
        onChanged();
      } else if (err instanceof ApiError && err.status === 422) {
        notify(err.message || 'Thin snippet (<300 chars) — Gemini skipped verification.', false);
      } else {
        notify(err instanceof Error ? err.message : 'Gemini verification failed', true);
      }
    } finally {
      setVerifyingAi(false);
    }
  };

  const handleFetchFullJd = async () => {
    if (!activeDetail || enrichingJd) return;
    setEnrichingJd(true);
    try {
      const res = await api.enrichJob(activeDetail.id);
      if (res.enriched) {
        notify(`Fetched full JD (${res.jd_len} chars)${res.source ? ` via ${res.source}` : ''}.`);
        if (latestJobIdRef.current === activeDetail.id) await fetchDetail(activeDetail.id);
        onChanged();
      } else {
        notify(res.reason || 'Could not fetch full JD — paste it manually below.', true);
        if (latestJobIdRef.current === activeDetail.id) setShowPasteJd(true);
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to fetch full JD', true);
    } finally {
      setEnrichingJd(false);
    }
  };

  const handleSavePastedJd = async () => {
    if (!activeDetail || !pastedJd.trim() || savingJd) return;
    setSavingJd(true);
    try {
      await api.updateJob(activeDetail.id, { jd_raw: pastedJd.trim() });
      if (latestJobIdRef.current === activeDetail.id) {
        setShowPasteJd(false);
        setPastedJd('');
        await fetchDetail(activeDetail.id);
      }
      notify('JD saved & rescored locally (0 Gemini quota).');
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save JD', true);
    } finally {
      setSavingJd(false);
    }
  };

  const handleAddReferrer = async (e: React.FormEvent) => {
    e.preventDefault();
    const target = activeDetail ?? headerJob;
    if (!target || savingRef) return;
    const cleanName = refName.trim();
    if (!cleanName) {
      notify('Enter a referrer name.', true);
      return;
    }
    const cleanLinkedin = refLinkedin.trim();
    if (cleanLinkedin && !safeHttpUrl(cleanLinkedin)) {
      notify('LinkedIn URL must start with https:// or http://', true);
      return;
    }
    setSavingRef(true);
    try {
      await api.createContact({
        company_id: target.company_id,
        company_name: target.company_name,
        job_id: target.id,
        name: cleanName,
        role: refRole.trim(),
        linkedin_url: cleanLinkedin,
        relationship_type: 'referral',
      });
      if (latestJobIdRef.current === target.id) {
        setRefName('');
        setRefRole('');
        setRefLinkedin('');
        setShowAddRef(false);
        await fetchDetail(target.id);
      }
      notify(`Added referrer ${cleanName} at ${target.company_name}.`);
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add referrer', true);
    } finally {
      setSavingRef(false);
    }
  };

  const compLabel = headerJob?.enrichment?.comp_band_lpa
    ? headerJob.enrichment.comp_source === 'jd_listed'
      ? headerJob.enrichment.comp_band_lpa
      : `Est. ${headerJob.enrichment.comp_band_lpa}`
    : headerJob?.salary_text || '';
  const showEvergreen = Boolean(
    headerJob?.enrichment?.evergreen_risk || headerJob?.enrichment?.freshness_flag === 'evergreen_60d_plus',
  );
  const postedLabel = headerJob ? formatShortDate(headerJob.date_posted || headerJob.discovered_at) : '';
  const workModeLabel =
    headerJob && headerJob.work_mode && headerJob.work_mode !== 'unknown'
      ? headerJob.work_mode.charAt(0).toUpperCase() + headerJob.work_mode.slice(1)
      : '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', minHeight: '100%' }}>
      {/* Sticky Action Header */}
      <div className="rd-reader-head">
        {headerJob ? (
          <>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16 }}>
              <div style={{ minWidth: 0, flex: 1 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
                  <h2 style={{ margin: 0, fontSize: 18, lineHeight: 1.3, color: 'var(--text)' }}>
                    {headerJob.title}
                  </h2>
                  {headerJob.status !== 'discovered' && <StatusBadge status={headerJob.status} />}
                  {headerJob.listing_closed && (
                    <span className="badge" style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10.5 }}>
                      Listing Closed
                    </span>
                  )}
                </div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    flexWrap: 'wrap',
                    fontSize: 12.5,
                    color: 'var(--text-muted)',
                  }}
                >
                  <strong style={{ color: 'var(--text)', fontWeight: 600 }}>{headerJob.company_name}</strong>
                  {headerJob.location && <span>· {headerJob.location}</span>}
                  {workModeLabel && <span>· {workModeLabel}</span>}
                  {postedLabel && postedLabel !== '—' && <span>· {postedLabel}</span>}
                  <span>·</span>
                  <AtsBadge ats={headerJob.ats_type} />
                </div>
              </div>

              {/* Single clear primary Chance % + compact Match % sub-label */}
              <div
                style={{
                  flexShrink: 0,
                  textAlign: 'right',
                  padding: '6px 10px',
                  borderRadius: 10,
                  background: chanceTone.bg,
                  color: chanceTone.color,
                  minWidth: 74,
                }}
                title={`Acceptability Chance: ${chance}% · Rule Match: ${headerJob.match_score}%`}
              >
                <div className="tabular" style={{ fontSize: 20, fontWeight: 700, lineHeight: 1.1 }}>
                  {chance}%
                </div>
                <div className="tabular" style={{ fontSize: 10.5, fontWeight: 500, opacity: 0.88, marginTop: 1 }}>
                  Match {headerJob.match_score}%
                </div>
              </div>
            </div>

            <div className="rd-reader-actions">
              {applyUrl ? (
                <a
                  href={applyUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn btn-primary btn-sm"
                >
                  Apply <ArrowUpRight size={13} />
                </a>
              ) : (
                <button type="button" className="btn btn-primary btn-sm" disabled title="No valid http(s) apply link saved">
                  Apply <ArrowUpRight size={13} />
                </button>
              )}
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onRequestMarkApplied(activeDetail ?? headerJob)}
                style={
                  isApplied
                    ? { background: 'var(--success-soft)', color: 'var(--success)', borderColor: 'transparent', fontWeight: 600 }
                    : undefined
                }
              >
                <Check size={13} /> {isApplied ? 'Applied ✓' : 'Applied'}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={statusBusy}
                onClick={handleShortlist}
                style={
                  isShortlisted
                    ? { background: 'var(--warning-soft)', color: 'var(--warning)', borderColor: 'transparent', fontWeight: 600 }
                    : undefined
                }
              >
                <Star size={13} fill={isShortlisted ? 'currentColor' : 'none'} />
                {isShortlisted ? 'Shortlisted' : 'Shortlist'}
              </button>
              <button type="button" className="btn btn-sm" disabled={statusBusy} onClick={handleSkip}>
                <X size={13} /> Skip
              </button>
              {referralUrl && (
                <a
                  href={referralUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn btn-sm"
                  title="Search LinkedIn People in Bengaluru at this company"
                >
                  Referral <ArrowUpRight size={13} />
                </a>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ marginLeft: 'auto' }}
                onClick={() => onOpenFullDrawer(headerJob.id)}
                title="Open full job drawer (Tailor, Snapshot, Timeline)"
              >
                <PanelRightOpen size={13} /> Drawer
              </button>
            </div>
          </>
        ) : (
          <div className="muted" style={{ fontSize: 13 }}>Loading role…</div>
        )}
      </div>

      {/* Body */}
      <div style={{ padding: '14px 18px 28px', display: 'flex', flexDirection: 'column', gap: 14 }}>
        {loadError && !activeDetail ? (
          <div
            style={{
              padding: '12px 14px',
              borderRadius: 10,
              border: '1px solid var(--danger-border)',
              background: 'var(--danger-soft)',
              color: 'var(--danger)',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 10,
              fontSize: 12.5,
            }}
          >
            <span>{loadError}</span>
            <button type="button" className="btn btn-sm" onClick={() => jobId !== null && fetchDetail(jobId)}>
              <RefreshCw size={12} /> Retry
            </button>
          </div>
        ) : !activeDetail && loading ? (
          <div className="muted" style={{ fontSize: 13, padding: '18px 2px' }}>
            Loading full job description, AI verdict, and referrers…
          </div>
        ) : activeDetail ? (
          <>
            {/* Decision Intelligence Strip */}
            <section
              aria-label="Decision intelligence"
              style={{
                background: 'var(--surface-alt)',
                border: '1px solid var(--border)',
                borderRadius: 12,
                padding: '11px 13px',
                display: 'flex',
                flexDirection: 'column',
                gap: 9,
              }}
            >
              {/* AI Verdict line + Re-verify */}
              <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                <div style={{ fontSize: 12.5, lineHeight: 1.45, flex: 1, minWidth: 200 }}>
                  {aiVerdict ? (
                    <>
                      <strong
                        style={{
                          color: isGo
                            ? 'var(--info)'
                            : aiVerdict.is_true_match
                              ? 'var(--success)'
                              : 'var(--danger)',
                          marginRight: 6,
                        }}
                      >
                        {isGo ? 'Go Track' : aiVerdict.is_true_match ? 'AI: Match' : 'AI: Mismatch'}
                      </strong>
                      <span style={{ color: 'var(--text)' }}>
                        {aiVerdict.verdict || aiVerdict.reject_reason || `${aiVerdict.fit_score}% fit`}
                      </span>
                      {minYoe !== null && (
                        <span className="muted" style={{ marginLeft: 6 }}>
                          · {minYoe}+y required
                        </span>
                      )}
                    </>
                  ) : (
                    <span className="muted">
                      {isThinJd
                        ? 'AI verdict pending — needs a full JD (≥300 chars).'
                        : 'Not yet verified by Gemini.'}
                      {minYoe !== null ? ` · ${minYoe}+y required` : ''}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={handleVerifyAi}
                  disabled={verifyingAi || isClosed || isThinNonDirect}
                  style={{ height: 28, fontSize: 11.5, padding: '0 9px', whiteSpace: 'nowrap' }}
                  title={
                    isClosed
                      ? 'Role is closed/inactive'
                      : isThinNonDirect
                        ? 'Fetch or paste a full JD (≥300 chars) first'
                        : 'Run Gemini qualification check'
                  }
                >
                  <Sparkles size={12} />{' '}
                  {verifyingAi
                    ? 'Verifying…'
                    : aiVerdict
                      ? 'Re-verify'
                      : isThinJd && !isThinNonDirect
                        ? 'Enrich & Verify'
                        : 'Verify'}
                </button>
              </div>

              {/* Informative subtle badges only */}
              {(activeDetail.enrichment?.healthcare_edge || showEvergreen || compLabel || activeDetail.enrichment?.best_resume_story) && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 11.5 }}>
                  {activeDetail.enrichment?.healthcare_edge && (
                    <span
                      className="badge"
                      style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 11 }}
                      title={(activeDetail.enrichment.healthcare_terms || []).join(', ')}
                    >
                      Healthcare Edge
                    </span>
                  )}
                  {showEvergreen && (
                    <span
                      className="badge"
                      style={{ background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 11 }}
                      title={activeDetail.enrichment?.evergreen_reason || 'Posted over 60 days ago'}
                    >
                      Evergreen &gt;60d
                    </span>
                  )}
                  {compLabel && (
                    <span
                      className="badge"
                      style={{
                        background: activeDetail.enrichment?.est_25l_plus ? 'var(--success-soft)' : 'var(--surface)',
                        color: activeDetail.enrichment?.est_25l_plus ? 'var(--success)' : 'var(--text-muted)',
                        border: activeDetail.enrichment?.est_25l_plus ? 'none' : '1px solid var(--border)',
                        fontSize: 11,
                      }}
                    >
                      {compLabel}
                    </span>
                  )}
                  {activeDetail.enrichment?.best_resume_story && (
                    <span className="muted" style={{ fontSize: 11.5 }}>
                      Best story: <strong style={{ color: 'var(--text)', fontWeight: 500 }}>{activeDetail.enrichment.best_resume_story}</strong>
                      {recommendedResume ? ` (${recommendedResume.name})` : ''}
                    </span>
                  )}
                </div>
              )}

              {/* Matched & Missing skill chips */}
              {(matchedSkills.length > 0 || missingSkills.length > 0) && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center' }}>
                  {matchedSkills.map((skill) => (
                    <span key={`m-${skill}`} className="rd-skill-chip matched">
                      {skill}
                    </span>
                  ))}
                  {missingSkills.map((skill) => (
                    <span key={`x-${skill}`} className="rd-skill-chip missing">
                      {skill}
                    </span>
                  ))}
                </div>
              )}
            </section>

            {/* Inline No JD (<300c) Action Box */}
            {isThinJd && (
              <div className="rd-inline-jd-box">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                  <div style={{ fontSize: 12.5 }}>
                    Thin snippet ({rawJdLen} chars) — Gemini verification skips stubs under 300 chars.
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={enrichingJd}
                      onClick={handleFetchFullJd}
                    >
                      <RefreshCw size={12} /> {enrichingJd ? 'Fetching…' : 'Fetch Full JD'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setShowPasteJd((v) => !v)}
                    >
                      {showPasteJd ? 'Hide Paste Box' : 'Paste JD'}
                    </button>
                  </div>
                </div>
                {showPasteJd && (
                  <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <textarea
                      rows={5}
                      value={pastedJd}
                      onChange={(e) => setPastedJd(e.target.value)}
                      placeholder="Paste the full job description here…"
                      style={{ width: '100%', fontSize: 12.5 }}
                    />
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={savingJd || !pastedJd.trim()}
                        onClick={handleSavePastedJd}
                      >
                        {savingJd ? 'Saving…' : 'Save & Rescore'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => {
                          setShowPasteJd(false);
                          setPastedJd('');
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Referrers at {company_name} */}
            <section className="rd-referrer-card" aria-label={`Referrers at ${activeDetail.company_name}`}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: companyReferrers.length > 0 || showAddRef ? 8 : 0 }}>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, fontWeight: 600, color: 'var(--text)' }}>
                  <Users size={13} />
                  <span>Referrers at {activeDetail.company_name}</span>
                  {companyReferrers.length > 0 && (
                    <span className="muted tabular" style={{ fontWeight: 500 }}>({companyReferrers.length})</span>
                  )}
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ height: 26, fontSize: 11.5, padding: '0 8px' }}
                  onClick={() => setShowAddRef((v) => !v)}
                >
                  <UserPlus size={12} /> {showAddRef ? 'Close' : '+ Quick Add Referrer'}
                </button>
              </div>

              {companyReferrers.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginBottom: showAddRef ? 8 : 0 }}>
                  {companyReferrers.map((c) => {
                    const li = safeHttpUrl(c.linkedin_url);
                    const mail = safeMailtoHref(c.email);
                    return (
                      <div
                        key={c.id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          fontSize: 12.5,
                          flexWrap: 'wrap',
                        }}
                      >
                        <span>
                          <strong style={{ fontWeight: 500 }}>{c.name}</strong>
                          {c.role && <span className="muted"> · {c.role}</span>}
                        </span>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                          {li && (
                            <a href={li} target="_blank" rel="noopener noreferrer" style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                              LinkedIn <ExternalLink size={11} />
                            </a>
                          )}
                          {mail && <a href={mail}>{c.email}</a>}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}

              {showAddRef && (
                <form
                  onSubmit={handleAddReferrer}
                  style={{ display: 'grid', gridTemplateColumns: 'minmax(110px, 1fr) minmax(110px, 1fr) minmax(140px, 1.3fr) auto', gap: 6, alignItems: 'center' }}
                >
                  <input
                    type="text"
                    placeholder="Name *"
                    value={refName}
                    onChange={(e) => setRefName(e.target.value)}
                    aria-label="Referrer name"
                    style={{ height: 32, fontSize: 12 }}
                    required
                  />
                  <input
                    type="text"
                    placeholder="Role (e.g. SDE-3)"
                    value={refRole}
                    onChange={(e) => setRefRole(e.target.value)}
                    aria-label="Referrer role"
                    style={{ height: 32, fontSize: 12 }}
                  />
                  <input
                    type="url"
                    placeholder="LinkedIn URL"
                    value={refLinkedin}
                    onChange={(e) => setRefLinkedin(e.target.value)}
                    aria-label="Referrer LinkedIn URL"
                    style={{ height: 32, fontSize: 12 }}
                  />
                  <button type="submit" className="btn btn-primary btn-sm" disabled={savingRef} style={{ height: 32 }}>
                    {savingRef ? 'Saving…' : 'Save'}
                  </button>
                </form>
              )}
            </section>

            {/* Clean Reader JD */}
            <article className="rd-reader-jd" aria-label="Job description">
              {jdParagraphs.length === 0 ? (
                <p className="muted" style={{ margin: 0 }}>
                  No job description text saved yet.
                </p>
              ) : (
                jdParagraphs.map((para, i) => (
                  <p key={i} style={{ margin: '0 0 12px', whiteSpace: 'pre-wrap' }}>
                    {renderHighlightedText(para, skillRegex, `p-${i}`)}
                  </p>
                ))
              )}
            </article>
          </>
        ) : null}
      </div>
    </div>
  );
}
