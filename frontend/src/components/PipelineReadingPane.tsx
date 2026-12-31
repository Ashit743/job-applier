import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowUpRight,
  Check,
  Clock,
  FileText,
  PanelRightOpen,
  RefreshCw,
  Send,
  Star,
  X,
} from 'lucide-react';
import { api } from '../api';
import { useApplyReturnPrompt } from '../hooks/useApplyReturnPrompt';
import type { Contact, Job, JobDetail, JobStatus, ResumeVariant } from '../types';
import { safeHttpUrl, buildReferralSearchUrl } from '../utils/urls';
import { formatShortDate, formatAge, getIstFollowUpIsoPlusDays } from '../utils/dates';
import { getScoreBadgeStyle, getStatusMeta, normalizeJdToParagraphs } from '../utils/jobMeta';
import { buildReferralDmTemplate, copyTextToClipboard, openReferralSearch } from '../utils/referral';
import type { AppliedCaptureDefaults } from './AppliedCaptureModal';
import { CompanyReferrersPanel } from './CompanyReferrersPanel';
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

function formatFreshness(job: Job): string {
  const flag = job.enrichment?.freshness_flag;
  if (flag) return flag.replace(/_/g, ' ');
  return formatAge(job.date_posted || job.discovered_at);
}

export function PipelineReadingPane({
  jobId,
  summaryJob = null,
  detailVersion = 0,
  inertBackground = false,
  resumes,
  contacts,
  onOpenFullDrawer,
  onRequestMarkApplied,
  onQuickStatus,
  onAdvanceNext,
  onBackToQueue,
  onChanged,
  notify,
}: {
  jobId: number | null;
  summaryJob?: Job | null;
  detailVersion?: number;
  inertBackground?: boolean;
  resumes: ResumeVariant[];
  contacts: Contact[];
  onOpenFullDrawer: (id: number) => void;
  onRequestMarkApplied: (job: Job, defaults?: AppliedCaptureDefaults) => void;
  onQuickStatus: (job: Job, status: JobStatus) => Promise<void>;
  onAdvanceNext: () => void;
  onBackToQueue?: () => void;
  onChanged: () => void;
  notify: (msg: string, isError?: boolean) => void;
}) {
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [statusBusy, setStatusBusy] = useState(false);
  const [expandRefForm, setExpandRefForm] = useState(false);

  const paneRef = useRef<HTMLDivElement | null>(null);
  const requestSeqRef = useRef(0);
  const latestJobIdRef = useRef<number | null>(jobId);
  latestJobIdRef.current = jobId;

  useEffect(() => {
    const el = paneRef.current;
    if (!el) return;
    (el as HTMLDivElement & { inert?: boolean }).inert = Boolean(inertBackground);
    return () => {
      (el as HTMLDivElement & { inert?: boolean }).inert = false;
    };
  }, [inertBackground, jobId, loading]);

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
    setExpandRefForm(false);
    setLoadError(null);
    if (jobId === null) {
      requestSeqRef.current += 1;
      setDetail(null);
      setLoading(false);
      return;
    }
    void fetchDetail(jobId);
  }, [jobId, detailVersion, fetchDetail]);

  // Never display stale JD/intelligence from a previously selected job during rapid J/K triage.
  const activeDetail = jobId !== null && detail && detail.id === jobId ? detail : null;
  const headerJob: Job | null =
    activeDetail ?? (jobId !== null && summaryJob && summaryJob.id === jobId ? summaryJob : null);

  const applyPrompt = useApplyReturnPrompt({
    jobs: headerJob ? [headerJob] : [],
  });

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
        <FileText size={26} style={{ opacity: 0.45, marginBottom: 8 }} aria-hidden="true" />
        <div>Select a role from the queue to inspect the full JD, match reasoning, and referrers.</div>
      </div>
    );
  }

  const chance = headerJob ? (headerJob.match_details?.acceptance_score ?? headerJob.match_score) : 0;
  const chanceStyle = getScoreBadgeStyle(chance, headerJob?.match_details?.blocked);
  const applyUrl = headerJob ? safeHttpUrl(headerJob.apply_url || headerJob.canonical_url) : null;
  const isShortlisted = headerJob?.status === 'shortlisted' || headerJob?.status === 'tailored';
  const isReferralRequested = headerJob?.status === 'referral_requested';
  const isApplied = headerJob?.status === 'applied';
  const statusMeta = headerJob ? getStatusMeta(headerJob.status) : null;

  const scoreTooltip = headerJob
    ? [
        `Chance: ${chance}%`,
        `Fit: ${headerJob.match_score}%`,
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

  const handleAskReferral = async () => {
    const target = activeDetail ?? headerJob;
    if (!target || statusBusy) return;
    openReferralSearch(target);
    const copied = await copyTextToClipboard(buildReferralDmTemplate(target));
    setStatusBusy(true);
    try {
      await api.updateJob(target.id, { status: 'referral_requested' });
      setExpandRefForm(true);
      notify(
        copied
          ? `Moved to Asked for Referral (+3d follow-up). DM template copied — add a referrer stub below.`
          : `Moved to Asked for Referral (+3d follow-up). Add a referrer stub below.`,
      );
      if (latestJobIdRef.current === target.id) await fetchDetail(target.id);
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update status to Asked for Referral', true);
    } finally {
      setStatusBusy(false);
    }
  };

  const handleNudgeReferral = async () => {
    const target = activeDetail ?? headerJob;
    if (!target || statusBusy) return;
    setStatusBusy(true);
    try {
      await api.updateJob(target.id, { follow_up_at: getIstFollowUpIsoPlusDays(2) });
      try {
        await api.addTimelineEvent(target.id, 'follow_up', 'Nudged referral follow-up by +2d');
      } catch {
        // non-blocking
      }
      notify(`Snoozed referral follow-up for ${target.company_name} by +2d.`);
      if (latestJobIdRef.current === target.id) await fetchDetail(target.id);
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to nudge follow-up', true);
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

  const postedRef = headerJob?.date_posted || headerJob?.discovered_at;
  const postedLabel = headerJob ? formatShortDate(postedRef) : '';
  const ageLabel = headerJob ? formatAge(postedRef) : '';
  const workModeLabel =
    headerJob && headerJob.work_mode && headerJob.work_mode !== 'unknown'
      ? headerJob.work_mode.charAt(0).toUpperCase() + headerJob.work_mode.slice(1)
      : '';

  return (
    <div
      ref={paneRef}
      aria-hidden={inertBackground || undefined}
      style={{ display: 'flex', flexDirection: 'column', minHeight: 0, flex: 1 }}
    >
      {/* Non-sticky title header */}
      <div className="rd-reader-head" style={{ flexShrink: 0 }}>
        {onBackToQueue && (
          <div style={{ marginBottom: 6 }}>
            <button
              type="button"
              className="btn btn-ghost btn-sm rd-split-back-btn"
              style={{ minHeight: 28, padding: '0 8px' }}
              onClick={onBackToQueue}
            >
              <ArrowLeft size={14} aria-hidden="true" /> Back to queue
            </button>
          </div>
        )}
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
                    style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 'var(--text-xs)' }}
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
                background: chanceStyle.background,
                color: chanceStyle.color,
                minWidth: 78,
              }}
              title={scoreTooltip}
            >
              <div className="tabular" style={{ fontSize: 20, fontWeight: 700, lineHeight: 1.1 }}>
                {headerJob.match_details?.blocked ? 'Blocked' : `${chance}%`}
              </div>
              <div className="tabular" style={{ fontSize: 'var(--text-xs)', fontWeight: 500, opacity: 0.9, marginTop: 1 }}>
                Chance · Fit {headerJob.match_score}%
              </div>
            </div>
          </div>
        ) : (
          <div className="muted" style={{ fontSize: 13 }}>Loading role…</div>
        )}
      </div>

      {/* Sticky Action Bar */}
      {headerJob && (
        <div className="rd-reader-actions" style={{ flexShrink: 0 }} role="toolbar" aria-label="Role actions">
          {applyUrl ? (
            <a
              href={applyUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              onClick={() => applyPrompt.trackExternalApply(activeDetail ?? headerJob)}
            >
              Apply <ArrowUpRight size={13} aria-hidden="true" />
            </a>
          ) : (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              disabled
              title="No valid http(s) apply link saved"
            >
              Apply <ArrowUpRight size={13} aria-hidden="true" />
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
            <Check size={13} aria-hidden="true" /> Applied
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={statusBusy}
            onClick={() => void handleAskReferral()}
            title="Open LinkedIn search, copy DM template, and move to Asked for Referral (+3d follow-up)"
            style={{
              minHeight: 28,
              ...(isReferralRequested
                ? {
                    background: 'var(--status-referral-requested-bg)',
                    color: 'var(--status-referral-requested-fg)',
                    borderColor: 'transparent',
                    fontWeight: 600,
                  }
                : {}),
            }}
          >
            <Send size={12} aria-hidden="true" /> {isReferralRequested ? 'Asked Referral' : 'Ask Referral'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={statusBusy}
            aria-pressed={isShortlisted}
            onClick={() => void handleShortlist()}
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
            <Star size={13} fill={isShortlisted ? 'currentColor' : 'none'} aria-hidden="true" />
            {isShortlisted ? 'Shortlisted' : 'Shortlist'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            style={{ minHeight: 28 }}
            disabled={statusBusy}
            onClick={() => void handleSkip()}
            title="Skip this role (X)"
          >
            <X size={13} aria-hidden="true" /> Skip
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            style={{ marginLeft: 'auto', minHeight: 28 }}
            onClick={() => onOpenFullDrawer(headerJob.id)}
            title="Open full job drawer (Tailor, Snapshot, Timeline)"
          >
            <PanelRightOpen size={13} aria-hidden="true" /> Drawer
          </button>
        </div>
      )}

      {/* Gentle post-Apply return prompt */}
      {applyPrompt.promptJob && headerJob && applyPrompt.promptJob.id === headerJob.id && (
        <div
          role="status"
          aria-live="polite"
          style={{
            margin: '10px 20px 0',
            padding: '8px 12px',
            borderRadius: 10,
            border: '1px solid var(--primary)',
            background: 'var(--primary-soft)',
            color: 'var(--primary-soft-text)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            flexWrap: 'wrap',
            fontSize: 12.5,
          }}
        >
          <span>
            Did you submit your application to <strong>{headerJob.company_name}</strong>?
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              onClick={() => {
                const target = applyPrompt.promptJob!;
                applyPrompt.dismissPrompt();
                onRequestMarkApplied(target);
              }}
            >
              Log Application
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minHeight: 28, color: 'var(--primary-soft-text)' }}
              onClick={applyPrompt.dismissPrompt}
            >
              Not yet
            </button>
          </div>
        </div>
      )}

      {/* Dedicated referral_requested follow-up actions */}
      {headerJob && isReferralRequested && (
        <div
          role="region"
          aria-label="Referral follow-up actions"
          style={{
            margin: '10px 20px 0',
            padding: '9px 12px',
            borderRadius: 10,
            background: 'var(--status-referral-requested-bg)',
            color: 'var(--status-referral-requested-fg)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            flexWrap: 'wrap',
            fontSize: 12.5,
          }}
        >
          <span style={{ fontWeight: 600 }}>
            Waiting on referral
            {headerJob.follow_up_at ? ` · Follow up ${formatShortDate(headerJob.follow_up_at)}` : ''}
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ minHeight: 28 }}
              disabled={statusBusy}
              onClick={() =>
                onRequestMarkApplied(activeDetail ?? headerJob, {
                  initialHadReferral: true,
                  initialChannel: 'Referral',
                })
              }
            >
              Got Referral → Applied
            </button>
            <button
              type="button"
              className="btn btn-sm"
              style={{ minHeight: 28 }}
              disabled={statusBusy}
              onClick={() => {
                if (applyUrl) window.open(applyUrl, '_blank', 'noopener,noreferrer');
                onRequestMarkApplied(activeDetail ?? headerJob, {
                  initialHadReferral: false,
                  initialChannel: 'Direct ATS',
                  initialNotes: 'Applied direct after no referral reply',
                });
              }}
            >
              No Reply → Apply Anyway
            </button>
            <button
              type="button"
              className="btn btn-sm"
              style={{ minHeight: 28 }}
              disabled={statusBusy}
              onClick={() => void handleNudgeReferral()}
            >
              <Clock size={12} aria-hidden="true" /> Nudge (+2d)
            </button>
          </div>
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
              <RefreshCw size={12} aria-hidden="true" /> Retry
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

            <CompanyReferrersPanel
              key={`${activeDetail.id}-${expandRefForm ? 'open' : 'closed'}`}
              job={activeDetail}
              contacts={companyReferrers}
              defaultShowForm={expandRefForm}
              allowQuickStub
              onSaved={handleDetailUpdated}
              notify={notify}
            />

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
