import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Check,
  ExternalLink,
  FileText,
  PanelRightOpen,
  RefreshCw,
  Star,
  UserPlus,
  Users,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { Contact, Job, JobDetail, JobStatus, ResumeVariant } from '../types';
import { safeHttpUrl, safeMailtoHref, buildReferralSearchUrl } from '../utils/urls';
import { formatShortDate, formatAge } from '../utils/dates';
import { getScoreTone, getStatusMeta, normalizeJdToParagraphs } from '../utils/jobMeta';
import { AtsBadge } from './StatusBadge';
import { JobDecisionStrip, getJobJdLength } from './job/JobDecisionStrip';
import { ThinJdCallout } from './job/ThinJdCallout';

// Re-export URL helpers for backward compatibility with existing importers.
export { safeHttpUrl, buildReferralSearchUrl };

function cssVar(token: string): string {
  return token.startsWith('var(') ? token : `var(${token})`;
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

function getScoreBadgeColors(score: number): { color: string; bg: string } {
  const tone = getScoreTone(score);
  if (tone === 'high') return { color: 'var(--success)', bg: 'var(--success-soft)' };
  if (tone === 'mid') return { color: 'var(--warning)', bg: 'var(--warning-soft)' };
  return { color: 'var(--danger)', bg: 'var(--danger-soft)' };
}

function formatFreshness(job: Job): string {
  const flag = job.enrichment?.freshness_flag;
  if (flag) return flag.replace(/_/g, ' ');
  return formatAge(job.date_posted || job.discovered_at);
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
  const [statusBusy, setStatusBusy] = useState(false);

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
    void fetchDetail(jobId);
  }, [jobId, fetchDetail]);

  // Never display stale JD/intelligence from a previously selected job during rapid J/K triage.
  const activeDetail = jobId !== null && detail && detail.id === jobId ? detail : null;
  const headerJob: Job | null =
    activeDetail ?? (jobId !== null && summaryJob && summaryJob.id === jobId ? summaryJob : null);

  const rawJdText = activeDetail?.jd_raw || '';
  const rawJdLen = activeDetail ? getJobJdLength(activeDetail) : 0;
  const isThinJd = activeDetail !== null && rawJdLen < 300;

  const matchedSkills = useMemo(
    () => activeDetail?.match_details?.matched_skills || headerJob?.match_details?.matched_skills || [],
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

  const handleDetailUpdated = useCallback(async () => {
    if (jobId !== null && latestJobIdRef.current === jobId) {
      await fetchDetail(jobId);
    }
    onChanged();
  }, [jobId, fetchDetail, onChanged]);

  if (jobId === null) {
    return (
      <div className="rd-empty">
        <FileText size={26} style={{ opacity: 0.45, marginBottom: 8 }} />
        <div>Select a role from the queue to inspect the full JD, match reasoning, and referrers.</div>
      </div>
    );
  }

  const chance = headerJob ? (headerJob.match_details?.acceptance_score ?? headerJob.match_score) : 0;
  const chanceTone = getScoreBadgeColors(chance);
  const applyUrl = headerJob ? safeHttpUrl(headerJob.apply_url || headerJob.canonical_url) : null;
  const referralUrl = headerJob
    ? safeHttpUrl(buildReferralSearchUrl(headerJob.company_name, headerJob.enrichment?.referral_search_url))
    : null;
  const isShortlisted = headerJob?.status === 'shortlisted' || headerJob?.status === 'tailored';
  const isApplied = headerJob?.status === 'applied';
  const statusMeta = headerJob ? getStatusMeta(headerJob.status) : null;

  const scoreTooltip = headerJob
    ? [
        `Best Chance: ${chance}%`,
        `Rule: ${headerJob.match_details?.rule_score ?? headerJob.match_score}%`,
        headerJob.match_details?.ai_verdict
          ? `AI: ${headerJob.match_details.ai_verdict.is_true_match ? 'Match' : 'Mismatch'} (${headerJob.match_details.ai_verdict.fit_score}%)`
          : null,
        `Freshness: ${formatFreshness(headerJob)}`,
      ]
        .filter(Boolean)
        .join(' · ')
    : '';

  const handleShortlist = async () => {
    const target = activeDetail ?? headerJob;
    if (!target || statusBusy) return;
    setStatusBusy(true);
    try {
      await onQuickStatus(target, isShortlisted ? 'discovered' : 'shortlisted');
      if (latestJobIdRef.current === target.id) void fetchDetail(target.id);
    } catch {
      // Caller notifies on error; stay on current state.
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
    } catch {
      // Stay on current role when skip fails so context is not lost.
    } finally {
      setStatusBusy(false);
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

  const postedRef = headerJob?.date_posted || headerJob?.discovered_at;
  const postedLabel = headerJob ? formatShortDate(postedRef) : '';
  const ageLabel = headerJob ? formatAge(postedRef) : '';
  const workModeLabel =
    headerJob && headerJob.work_mode && headerJob.work_mode !== 'unknown'
      ? headerJob.work_mode.charAt(0).toUpperCase() + headerJob.work_mode.slice(1)
      : '';

  return (
    <>
      {/* Non-sticky title header */}
      <div className="rd-reader-head" style={{ flexShrink: 0 }}>
        {headerJob ? (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 16 }}>
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
                <h2 className="rd-reader-title" style={{ fontSize: 18 }}>
                  {headerJob.title}
                </h2>
                {headerJob.status !== 'discovered' && statusMeta && (
                  <span
                    className={statusMeta.badgeClass}
                    data-kind={headerJob.status}
                    style={{
                      background: cssVar(statusMeta.softVar),
                      color: cssVar(statusMeta.colorVar),
                    }}
                  >
                    {statusMeta.label}
                  </span>
                )}
                {headerJob.listing_closed && (
                  <span
                    className="badge"
                    style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 10.5 }}
                  >
                    Listing Closed
                  </span>
                )}
              </div>
              <div className="rd-reader-meta" style={{ fontSize: 12.5, gap: '4px 6px' }}>
                <strong style={{ color: 'var(--text)', fontWeight: 600 }}>{headerJob.company_name}</strong>
                {headerJob.location && <span>· {headerJob.location}</span>}
                {workModeLabel && <span>· {workModeLabel}</span>}
                {postedLabel && postedLabel !== '—' && (
                  <span className="tabular">
                    · {postedLabel}
                    {ageLabel && ageLabel !== '—' ? ` (${ageLabel})` : ''}
                  </span>
                )}
                <span>·</span>
                <AtsBadge ats={headerJob.ats_type} />
              </div>
            </div>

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
              title={scoreTooltip}
            >
              <div className="tabular" style={{ fontSize: 20, fontWeight: 700, lineHeight: 1.1 }}>
                {chance}%
              </div>
              <div className="tabular" style={{ fontSize: 10.5, fontWeight: 500, opacity: 0.88, marginTop: 1 }}>
                Match {headerJob.match_score}%
              </div>
            </div>
          </div>
        ) : (
          <div className="muted" style={{ fontSize: 13 }}>Loading role…</div>
        )}
      </div>

      {/* Sticky Action Bar — hoisted directly as sibling inside scrollable .rd-split-detail */}
      {headerJob && (
        <div className="rd-reader-actions" style={{ flexShrink: 0 }} role="toolbar" aria-label="Role actions">
          {applyUrl ? (
            <a
              href={applyUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
            >
              Apply <ArrowUpRight size={13} />
            </a>
          ) : (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              disabled
              title="No valid http(s) apply link saved"
            >
              Apply <ArrowUpRight size={13} />
            </button>
          )}
          <button
            type="button"
            className="btn btn-sm"
            style={{
              minHeight: 28,
              ...(isApplied
                ? {
                    background: 'var(--success-soft)',
                    color: 'var(--success)',
                    borderColor: 'transparent',
                    fontWeight: 600,
                  }
                : {}),
            }}
            onClick={() => onRequestMarkApplied(activeDetail ?? headerJob)}
          >
            <Check size={13} /> Applied
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={statusBusy}
            aria-pressed={isShortlisted}
            onClick={handleShortlist}
            style={{
              minHeight: 28,
              ...(isShortlisted
                ? {
                    background: 'var(--warning-soft)',
                    color: 'var(--warning)',
                    borderColor: 'transparent',
                    fontWeight: 600,
                  }
                : {}),
            }}
          >
            <Star size={13} fill={isShortlisted ? 'currentColor' : 'none'} />
            {isShortlisted ? 'Shortlisted' : 'Shortlist'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            style={{ minHeight: 28 }}
            disabled={statusBusy}
            onClick={handleSkip}
            title="Skip this role (X)"
          >
            <X size={13} /> Skip
          </button>
          {referralUrl && (
            <a
              href={referralUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-sm"
              style={{ minHeight: 28 }}
              title="Search LinkedIn People in Bengaluru at this company (R)"
              aria-label={`Find referrals at ${headerJob.company_name}`}
            >
              Referral <ArrowUpRight size={13} />
            </a>
          )}
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ marginLeft: 'auto', minHeight: 28 }}
            onClick={() => onOpenFullDrawer(headerJob.id)}
            title="Open full job drawer (Tailor, Snapshot, Timeline)"
          >
            <PanelRightOpen size={13} /> Drawer
          </button>
        </div>
      )}

      {/* Scrollable Reading Body */}
      <div className="rd-reader-body" style={{ padding: '14px 20px 32px', gap: 14, maxWidth: '82ch' }}>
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
            <button
              type="button"
              className="btn btn-sm"
              style={{ minHeight: 28 }}
              onClick={() => jobId !== null && void fetchDetail(jobId)}
            >
              <RefreshCw size={12} /> Retry
            </button>
          </div>
        ) : !activeDetail && loading ? (
          <div className="muted" style={{ fontSize: 13, padding: '18px 2px' }}>
            Loading full job description, AI verdict, and referrers…
          </div>
        ) : activeDetail ? (
          <>
            <JobDecisionStrip
              job={activeDetail}
              resumes={resumes}
              onUpdated={handleDetailUpdated}
              notify={notify}
            />

            {isThinJd && (
              <ThinJdCallout
                jobId={activeDetail.id}
                jdLen={rawJdLen}
                isClosed={activeDetail.is_active === false}
                onUpdated={handleDetailUpdated}
                notify={notify}
              />
            )}

            {/* Referrers card */}
            <section
              className="rd-referrer-card"
              aria-label={`Referrers at ${activeDetail.company_name}`}
              style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  flexWrap: 'wrap',
                }}
              >
                <div
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    fontSize: 12.5,
                    fontWeight: 600,
                    color: 'var(--text)',
                  }}
                >
                  <Users size={13} />
                  <span>Referrers at {activeDetail.company_name}</span>
                  {companyReferrers.length > 0 && (
                    <span className="muted tabular" style={{ fontWeight: 500 }}>
                      ({companyReferrers.length})
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ minHeight: 28, fontSize: 11.5, padding: '0 8px' }}
                  aria-expanded={showAddRef}
                  onClick={() => setShowAddRef((v) => !v)}
                >
                  <UserPlus size={12} /> {showAddRef ? 'Close' : '+ Quick Add Referrer'}
                </button>
              </div>

              {companyReferrers.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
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
                            <a
                              href={li}
                              target="_blank"
                              rel="noopener noreferrer"
                              style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}
                            >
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
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: 6,
                    alignItems: 'center',
                  }}
                >
                  <input
                    type="text"
                    placeholder="Name *"
                    value={refName}
                    onChange={(e) => setRefName(e.target.value)}
                    aria-label="Referrer name"
                    style={{ flex: '1 1 130px', minWidth: 110, height: 32, fontSize: 12 }}
                    required
                  />
                  <input
                    type="text"
                    placeholder="Role (e.g. SDE-3)"
                    value={refRole}
                    onChange={(e) => setRefRole(e.target.value)}
                    aria-label="Referrer role"
                    style={{ flex: '1 1 130px', minWidth: 110, height: 32, fontSize: 12 }}
                  />
                  <input
                    type="url"
                    placeholder="LinkedIn URL"
                    value={refLinkedin}
                    onChange={(e) => setRefLinkedin(e.target.value)}
                    aria-label="Referrer LinkedIn URL"
                    style={{ flex: '1.4 1 160px', minWidth: 130, height: 32, fontSize: 12 }}
                  />
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={savingRef}
                    style={{ minHeight: 32, flexShrink: 0 }}
                  >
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
    </>
  );
}
