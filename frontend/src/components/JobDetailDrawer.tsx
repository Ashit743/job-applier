import React, { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Download, ExternalLink, Plus, Printer, Sparkles, Trash2, X } from 'lucide-react';
import { ApiError, api } from '../api';
import {
  JOB_STATUSES,
  type JobDetail,
  type JobStatus,
  type QAPair,
  type ResumeVariant,
  type TailorPack,
} from '../types';
import { AtsBadge, ScorePill, StatusBadge, formatShortDate } from './StatusBadge';

function decodeJdDisplay(raw: string | undefined): string {
  if (!raw) return 'No JD text saved yet.';
  return raw
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]{2,}/g, ' ');
}

const EDUCATION_LABELS: Record<string, string> = {
  tier1_restricted: 'Tier-1 college preferred',
  btech_cs: 'B.Tech / CS degree',
  not_stated: 'Not stated',
};

const FRESHNESS_LABELS: Record<string, string> = {
  fresh_3d: 'Fresh (≤3d)',
  recent_7d: 'Recent (≤7d)',
  active_21d: 'Active (≤21d)',
  aging_60d: 'Aging (22–60d)',
  evergreen_60d_plus: 'Evergreen (60d+)',
  undated: 'Undated',
};

const ONCALL_LABELS: Record<string, string> = {
  yes: 'Yes',
  possible: 'Possible',
  no: 'No',
};

const APPLY_KIND_LABELS: Record<string, string> = {
  direct_ats: 'Direct ATS',
  enterprise_portal: 'Enterprise Portal',
  aggregator: 'Aggregator',
  email_alert: 'Email Alert',
  manual: 'Manual',
};

const SIGNAL_TOKEN_LABELS: Record<string, string> = {
  established_product: 'Established Product',
  early_or_unverified: 'Early / Unverified',
  service_suspect: 'Service suspect',
  fresh_3d: 'Fresh (≤3d)',
  recent_7d: 'Recent (≤7d)',
  active_21d: 'Active (≤21d)',
  aging_60d: 'Aging (22–60d)',
  evergreen_60d_plus: 'Evergreen (60d+)',
  btech_cs: 'B.Tech / CS degree',
  tier1_restricted: 'Tier-1 college preferred',
  not_stated: 'Not stated',
  immediate_30d: '≤30d / Immediate',
  standard_60d_ok: '60–90d OK',
  future_go_track: 'Future Go track',
  apply_9am_ist: 'Apply 9 AM IST',
  referral_first: 'Referral first',
  direct_ats: 'Direct ATS',
  stub_metadata: 'Title / alert only',
  full_jd: 'Full JD',
};

function formatEnumLabel(value: string | undefined | null, map: Record<string, string>): string {
  if (!value) return '—';
  if (map[value]) return map[value];
  return value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function humanizeSignalText(text: string): string {
  return text.replace(
    /\b(established_product|early_or_unverified|service_suspect|fresh_3d|recent_7d|active_21d|aging_60d|evergreen_60d_plus|btech_cs|tier1_restricted|not_stated|immediate_30d|standard_60d_ok|future_go_track|apply_9am_ist|referral_first|direct_ats|stub_metadata|full_jd)\b/g,
    (tok) => SIGNAL_TOKEN_LABELS[tok] || tok,
  );
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface Props {
  jobId: number;
  resumes: ResumeVariant[];
  queueIds?: number[];
  onNavigateJob?: (jobId: number) => void;
  onClose: () => void;
  onChanged: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function JobDetailDrawer({
  jobId,
  resumes,
  queueIds = [],
  onNavigateJob,
  onClose,
  onChanged,
  notify,
}: Props) {
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<'overview' | 'tailor' | 'application' | 'timeline'>('overview');
  const [tailorPack, setTailorPack] = useState<TailorPack | null>(null);
  const [tailoring, setTailoring] = useState(false);
  const [verifyingAi, setVerifyingAi] = useState(false);
  const [enrichingJd, setEnrichingJd] = useState(false);
  const [showPasteJd, setShowPasteJd] = useState(false);
  const [pastedJd, setPastedJd] = useState('');
  const [confirmDeleteJob, setConfirmDeleteJob] = useState(false);
  const [confirmDeleteEventId, setConfirmDeleteEventId] = useState<number | null>(null);
  const detailSeqRef = useRef(0);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  // Application form state
  const [resumeId, setResumeId] = useState<number | ''>('');
  const [coverLetter, setCoverLetter] = useState('');
  const [confirmationId, setConfirmationId] = useState('');
  const [followUpDate, setFollowUpDate] = useState('');
  const [appNotes, setAppNotes] = useState('');
  const [hadReferral, setHadReferral] = useState(false);
  const [appliedHourIst, setAppliedHourIst] = useState<string>('');
  const [qaPairs, setQaPairs] = useState<QAPair[]>([]);

  // Notes & timeline
  const [jobNotes, setJobNotes] = useState('');
  const [eventSummary, setEventSummary] = useState('');
  const [eventType, setEventType] = useState('note');
  const [saving, setSaving] = useState(false);

  const loadDetail = async () => {
    const seq = ++detailSeqRef.current;
    setLoading(true);
    try {
      const data = await api.getJob(jobId);
      if (seq !== detailSeqRef.current) return;
      setDetail(data);
      setJobNotes(data.notes || '');
      setFollowUpDate(data.follow_up_at ? data.follow_up_at.slice(0, 10) : '');
      if (data.application) {
        setResumeId(data.application.resume_variant_id ?? '');
        setCoverLetter(data.application.cover_letter || '');
        setConfirmationId(data.application.confirmation_id || '');
        setAppNotes(data.application.notes || '');
        setHadReferral(Boolean(data.application.had_referral));
        setAppliedHourIst(
          data.application.applied_hour_ist !== null && data.application.applied_hour_ist !== undefined
            ? String(data.application.applied_hour_ist)
            : '',
        );
        setQaPairs(data.application.submitted_qa || []);
      } else {
        const def = resumes.find((r) => r.is_default);
        setResumeId(def?.id ?? '');
        setCoverLetter('');
        setConfirmationId('');
        setAppNotes('');
        setHadReferral(false);
        setAppliedHourIst('');
        setQaPairs([]);
      }
    } catch (err) {
      if (seq !== detailSeqRef.current) return;
      notify(err instanceof Error ? err.message : 'Failed to load job details', true);
      onClose();
    } finally {
      if (seq === detailSeqRef.current) setLoading(false);
    }
  };

  const queueIndex = queueIds.indexOf(jobId);
  const prevJobId = queueIndex > 0 ? queueIds[queueIndex - 1] : null;
  const nextJobId = queueIndex >= 0 && queueIndex < queueIds.length - 1 ? queueIds[queueIndex + 1] : null;

  useEffect(() => {
    setTailorPack(null);
    setConfirmDeleteJob(false);
    setConfirmDeleteEventId(null);
    setShowPasteJd(false);
    setPastedJd('');
    loadDetail();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  useEffect(() => {
    const prevFocused = document.activeElement as HTMLElement | null;
    closeBtnRef.current?.focus();
    return () => {
      if (prevFocused && prevFocused.isConnected) prevFocused.focus();
    };
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.key === 'Tab' && drawerRef.current) {
        const focusables = Array.from(drawerRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
          (el) => el.offsetParent !== null,
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (e.shiftKey) {
          if (!active || active === first || !drawerRef.current.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !drawerRef.current.contains(active)) {
          e.preventDefault();
          first.focus();
        }
        return;
      }
      const target = e.target as HTMLElement | null;
      const tag = (target?.tagName || '').toLowerCase();
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.repeat) return;
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable || e.metaKey || e.ctrlKey || e.altKey) return;
      const kl = e.key.toLowerCase();
      if ((kl === 'j' || e.key === 'ArrowRight') && nextJobId !== null && onNavigateJob) {
        e.preventDefault();
        onNavigateJob(nextJobId);
      } else if ((kl === 'k' || e.key === 'ArrowLeft') && prevJobId !== null && onNavigateJob) {
        e.preventDefault();
        onNavigateJob(prevJobId);
      } else if (kl === 's' && detail && detail.id === jobId && !loading) {
        e.preventDefault();
        handleStatusChange(detail.status === 'shortlisted' ? 'discovered' : 'shortlisted');
      } else if (kl === 'x' && detail && detail.id === jobId && !loading) {
        e.preventDefault();
        handleStatusChange('skipped');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail, jobId, loading, prevJobId, nextJobId, onNavigateJob, onClose]);

  const handleStatusChange = async (newStatus: JobStatus) => {
    if (!detail) return;
    try {
      await api.updateJob(detail.id, { status: newStatus });
      notify(`Status updated to ${newStatus}`);
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Status update failed', true);
    }
  };

  const handleSaveJobNotes = async () => {
    if (!detail) return;
    setSaving(true);
    try {
      await api.updateJob(detail.id, {
        notes: jobNotes,
        follow_up_at: followUpDate ? new Date(`${followUpDate}T09:00:00Z`).toISOString() : undefined,
      });
      notify('Notes & follow-up saved.');
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save notes', true);
    } finally {
      setSaving(false);
    }
  };

  const handleSaveApplication = async (markApplied: boolean) => {
    if (!detail) return;
    setSaving(true);
    try {
      const parsedHour = appliedHourIst.trim() === '' ? null : Number(appliedHourIst);
      await api.saveApplication(detail.id, {
        resume_variant_id: resumeId === '' ? null : Number(resumeId),
        cover_letter: coverLetter,
        submitted_qa: qaPairs.filter((qa) => qa.question.trim() || qa.answer.trim()),
        confirmation_id: confirmationId,
        applied_hour_ist:
          parsedHour !== null && Number.isInteger(parsedHour) && parsedHour >= 0 && parsedHour <= 23
            ? parsedHour
            : null,
        had_referral: hadReferral,
        follow_up_at: followUpDate ? new Date(`${followUpDate}T09:00:00Z`).toISOString() : null,
        notes: appNotes,
        mark_applied: markApplied,
      });
      notify(markApplied ? 'Marked as Applied with snapshot saved!' : 'Application draft saved.');
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save application', true);
    } finally {
      setSaving(false);
    }
  };

  const handleAddEvent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!detail || !eventSummary.trim()) return;
    try {
      await api.addTimelineEvent(detail.id, eventType, eventSummary.trim());
      setEventSummary('');
      notify('Timeline event logged.');
      await loadDetail();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add event', true);
    }
  };

  const handleGenerateTailor = async () => {
    if (!detail) return;
    setTailoring(true);
    try {
      const pack = await api.tailorJob(detail.id);
      setTailorPack(pack);
      if (pack.recommended_resume_id && !resumeId) {
        setResumeId(pack.recommended_resume_id);
      }
      notify(pack.mode === 'llm' ? `Tailored via ${pack.provider}!` : 'Generated grounded local tailoring pack.');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Tailoring failed', true);
    } finally {
      setTailoring(false);
    }
  };

  const handleVerifyAi = async () => {
    if (!detail) return;
    setVerifyingAi(true);
    try {
      const res = await api.verifyJobAi(detail.id);
      const ok = Boolean(res.verdict?.is_true_match);
      notify(ok ? `Gemini verified MATCH (${res.match_score}%).` : `Gemini flagged MISMATCH (${res.match_score}%).`, !ok);
      await loadDetail();
      onChanged();
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        notify(err.message || 'Official URL returned 404 — job marked closed.', false);
        await loadDetail();
        onChanged();
      } else if (err instanceof ApiError && err.status === 422) {
        notify(err.message || 'No full JD (<300 chars) — skipped Gemini verification.', false);
      } else {
        notify(err instanceof Error ? err.message : 'Gemini verification failed', true);
      }
    } finally {
      setVerifyingAi(false);
    }
  };

  const handleEnrichJd = async () => {
    if (!detail) return;
    setEnrichingJd(true);
    try {
      const res = await api.enrichJob(detail.id);
      if (res.enriched) {
        notify(`Fetched full JD (${res.jd_len} chars)${res.source ? ` via ${res.source}` : ''}.`);
        await loadDetail();
        onChanged();
      } else {
        notify(res.reason || 'Could not fetch full JD — paste it manually below.', true);
        setShowPasteJd(true);
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to fetch full JD', true);
    } finally {
      setEnrichingJd(false);
    }
  };

  const handleSavePastedJd = async () => {
    if (!detail || !pastedJd.trim()) return;
    setSaving(true);
    try {
      await api.updateJob(detail.id, { jd_raw: pastedJd.trim() });
      setShowPasteJd(false);
      setPastedJd('');
      notify('JD saved & re-scored locally.');
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save JD', true);
    } finally {
      setSaving(false);
    }
  };

  const handleUseCoverLetter = () => {
    if (!tailorPack) return;
    setCoverLetter(tailorPack.cover_letter);
    if (tailorPack.recommended_resume_id) setResumeId(tailorPack.recommended_resume_id);
    setTab('application');
    notify('Copied tailored cover letter into Application Snapshot.');
  };

  const handleDelete = async () => {
    if (!detail) return;
    try {
      await api.deleteJob(detail.id);
      notify('Job deleted.');
      onChanged();
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to delete job', true);
    }
  };

  const jdLen = detail ? (detail.jd_len ?? (detail.jd_raw || '').trim().length) : 0;

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <div
        ref={drawerRef}
        tabIndex={-1}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={detail ? `${detail.title} details` : 'Job details'}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div style={{ minWidth: 0 }}>
            {detail ? (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                  <AtsBadge ats={detail.ats_type} />
                  <StatusBadge status={detail.status} />
                  <span title={`Acceptability Chance: ${detail.match_details?.acceptance_score ?? detail.match_score}% · Rule Fit: ${detail.match_score}%`} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                    <ScorePill score={detail.match_details?.acceptance_score ?? detail.match_score} blocked={detail.match_details?.blocked} />
                    <span className="muted tabular" style={{ fontSize: 11 }}>Fit {detail.match_score}%</span>
                  </span>
                  {detail.company_type === 'gcc' && (
                    <span className="badge" style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)' }}>GCC</span>
                  )}
                  {detail.company_type === 'established_product' && (
                    <span className="badge" style={{ background: 'var(--success-soft)', color: 'var(--success)' }}>Established Product</span>
                  )}
                  {detail.company_type === 'early_or_unverified' && (
                    <span className="badge" style={{ background: 'var(--surface-alt)', color: 'var(--text-muted)' }} title={detail.company_type_reason}>
                      Unverified / Early
                    </span>
                  )}
                  {detail.company_type === 'service_suspect' && (
                    <span className="badge" style={{ background: 'var(--warning-soft)', color: 'var(--warning)' }} title={detail.company_type_reason}>
                      Service?
                    </span>
                  )}
                  {detail.enrichment?.healthcare_edge && (
                    <span
                      className="badge"
                      style={{ background: 'var(--success-soft)', color: 'var(--success)' }}
                      title={`Healthcare/Pharma domain edge: ${(detail.enrichment.healthcare_terms || []).join(', ')}`}
                    >
                      Healthcare Edge
                    </span>
                  )}
                  {detail.listing_closed && (
                    <span
                      className="badge"
                      style={{ background: 'var(--danger-soft)', color: 'var(--danger)' }}
                      title={`Posting marked closed (missed ${detail.missed_sync_count ?? 0} sync(s) or failed liveness check).`}
                    >
                      Listing Closed
                    </span>
                  )}
                  {detail.is_active === false && !detail.listing_closed && (
                    <span className="badge" style={{ background: 'var(--surface-alt)', color: 'var(--text-subtle)' }}>Closed</span>
                  )}
                </div>
                <h2 style={{ margin: 0, fontSize: 19 }}>
                  {detail.title}
                  {loading && detail.id !== jobId && (
                    <span className="muted" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>Loading next…</span>
                  )}
                </h2>
                <div className="muted" style={{ marginTop: 2 }}>
                  {detail.company_name}
                  {detail.location ? ` · ${detail.location}` : ''}
                  {detail.work_mode !== 'unknown' ? ` · ${detail.work_mode}` : ''}
                  {detail.salary_text ? ` · ${detail.salary_text}` : ''}
                </div>
              </>
            ) : (
              <div>Loading job...</div>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            {queueIds.length > 1 && queueIndex >= 0 && onNavigateJob && (
              <>
                <span className="muted tabular" style={{ fontSize: 11.5, marginRight: 2 }}>
                  {queueIndex + 1}/{queueIds.length}
                </span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ padding: '4px 6px' }}
                  disabled={prevJobId === null}
                  onClick={() => prevJobId !== null && onNavigateJob(prevJobId)}
                  title="Previous job (K or ←)"
                  aria-label="Previous job"
                >
                  <ChevronLeft size={16} />
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ padding: '4px 6px' }}
                  disabled={nextJobId === null}
                  onClick={() => nextJobId !== null && onNavigateJob(nextJobId)}
                  title="Next job (J or →)"
                  aria-label="Next job"
                >
                  <ChevronRight size={16} />
                </button>
              </>
            )}
            <button ref={closeBtnRef} className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
              <X size={18} />
            </button>
          </div>
        </div>

        {!detail ? (
          <div className="drawer-body muted">Loading details...</div>
        ) : (
          <div className="drawer-body" style={loading && detail.id !== jobId ? { opacity: 0.65, transition: 'opacity 0.12s' } : undefined}>
            {/* Quick action bar */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <select
                value={detail.status}
                onChange={(e) => handleStatusChange(e.target.value as JobStatus)}
                style={{ fontWeight: 500, textTransform: 'capitalize' }}
              >
                {JOB_STATUSES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
              <a
                href={detail.apply_url || detail.canonical_url}
                target="_blank"
                rel="noreferrer"
                className="btn btn-primary btn-sm"
              >
                <ExternalLink size={14} /> Open Posting
              </a>
              {detail.enrichment?.referral_search_url && (
                <a
                  href={detail.enrichment.referral_search_url}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-sm"
                  title="Open LinkedIn People search for Bengaluru engineers/managers at this company"
                >
                  Find Referrals
                </a>
              )}
              <button className="btn btn-sm" onClick={() => setTab('application')}>
                Record Application
              </button>
              {(() => {
                const isThin = jdLen < 300;
                const isClosed = detail.is_active === false;
                const isThinNonDirect = isThin && detail.primary_apply_kind !== 'direct_ats';
                const hasVerdict = Boolean(detail.match_details?.ai_verdict);
                return (
                  <button
                    className="btn btn-sm"
                    onClick={handleVerifyAi}
                    disabled={verifyingAi || isClosed || isThinNonDirect}
                    title={
                      isClosed
                        ? 'Job is closed/inactive'
                        : isThinNonDirect
                          ? 'No full JD (<300 chars) on non-direct alert — fetch or paste JD below first'
                          : isThin
                            ? 'Enriches official JD first, then runs Gemini if >=300 chars'
                            : 'Run Gemini JD Qualifications Verifier (requires GEMINI_API_KEY)'
                    }
                  >
                    <Sparkles size={14} />{' '}
                    {verifyingAi
                      ? 'Verifying...'
                      : isThinNonDirect
                        ? 'No JD · Skip AI'
                        : isThin
                          ? 'Enrich & Verify'
                          : hasVerdict
                            ? 'Re-verify'
                            : 'Verify with Gemini'}
                  </button>
                );
              })()}
            </div>

            <div className="tabs">
              <button className={`tab-btn ${tab === 'overview' ? 'active' : ''}`} onClick={() => setTab('overview')}>
                Overview & JD
              </button>
              <button className={`tab-btn ${tab === 'tailor' ? 'active' : ''}`} onClick={() => setTab('tailor')}>
                Tailor
              </button>
              <button className={`tab-btn ${tab === 'application' ? 'active' : ''}`} onClick={() => setTab('application')}>
                Application Snapshot
              </button>
              <button className={`tab-btn ${tab === 'timeline' ? 'active' : ''}`} onClick={() => setTab('timeline')}>
                Timeline ({detail.timeline.length})
              </button>
            </div>

            {tab === 'overview' && (
              <>
                {jdLen < 300 && (
                  <div className="alert alert-warn" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div>
                      <strong>Short JD ({jdLen} chars):</strong>{' '}
                      Only a short snippet was captured. Fetch the official JD or paste it manually to unlock local re-scoring and Gemini verification.
                    </div>
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={handleEnrichJd}
                        disabled={enrichingJd || detail.is_active === false}
                      >
                        {enrichingJd ? 'Fetching JD…' : 'Fetch Full JD'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => setShowPasteJd((v) => !v)}
                        aria-expanded={showPasteJd}
                      >
                        {showPasteJd ? 'Hide Paste JD' : 'Paste JD'}
                      </button>
                    </div>
                    {showPasteJd && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                        <textarea
                          rows={6}
                          value={pastedJd}
                          onChange={(e) => setPastedJd(e.target.value)}
                          placeholder="Paste the full job description here (300+ chars unlocks Gemini verification)..."
                          aria-label="Paste full job description"
                          style={{ width: '100%' }}
                        />
                        <div style={{ display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' }}>
                          <span className="muted tabular" style={{ fontSize: 11.5 }}>{pastedJd.trim().length} chars</span>
                          <div style={{ display: 'flex', gap: 8 }}>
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
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={handleSavePastedJd}
                              disabled={saving || pastedJd.trim().length === 0}
                            >
                              {saving ? 'Saving…' : 'Save & Re-score'}
                            </button>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {detail.enrichment && (
                  <div className="card" style={{ padding: 14, background: 'var(--bg)' }}>
                    <div className="card-title" style={{ marginBottom: 8, fontSize: 13.5 }}>
                      <span>Role &amp; Company Intelligence</span>
                      <span
                        className="badge"
                        style={{
                          background:
                            detail.enrichment.jd_completeness === 'full'
                              ? 'var(--success-soft)'
                              : detail.enrichment.jd_completeness === 'teaser'
                                ? 'var(--primary-soft)'
                                : 'var(--warning-soft)',
                          color:
                            detail.enrichment.jd_completeness === 'full'
                              ? 'var(--success)'
                              : detail.enrichment.jd_completeness === 'teaser'
                                ? 'var(--primary-soft-text)'
                                : 'var(--warning)',
                        }}
                      >
                        {detail.enrichment.jd_completeness === 'full' ? 'Full JD' : detail.enrichment.jd_completeness === 'teaser' ? 'Teaser JD' : 'Short JD'}
                      </span>
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10, fontSize: 12.5 }}>
                      <div>
                        <div className="muted" style={{ fontSize: 11 }}>SDE-2 Comp</div>
                        <strong>{detail.enrichment.comp_band_lpa || 'Not benchmarked'}</strong>{' '}
                        {detail.enrichment.comp_source === 'est_band' && <span className="muted">(Est.)</span>}
                        {detail.enrichment.comp_source === 'jd_listed' && <span className="muted">(JD)</span>}
                      </div>
                      <div>
                        <div className="muted" style={{ fontSize: 11 }}>Notice Period</div>
                        <strong style={{ color: detail.enrichment.notice_flag === 'immediate_30d' ? 'var(--danger)' : 'var(--text)' }}>
                          {detail.enrichment.notice_flag === 'immediate_30d' ? '≤30d / Immediate?' : detail.enrichment.notice_flag === 'standard_60d_ok' ? '60–90d OK' : 'Not stated'}
                        </strong>
                      </div>
                      {detail.enrichment.team_domain && (
                        <div>
                          <div className="muted" style={{ fontSize: 11 }}>Team Domain</div>
                          <strong>{detail.enrichment.team_domain}</strong>
                        </div>
                      )}
                      {detail.enrichment.interview_style && (
                        <div>
                          <div className="muted" style={{ fontSize: 11 }}>Interview Style</div>
                          <strong>{detail.enrichment.interview_style}</strong>
                        </div>
                      )}
                    </div>
                    {detail.enrichment.best_resume_story && (
                      <div
                        style={{
                          marginTop: 8,
                          paddingTop: 8,
                          borderTop: '1px solid var(--border)',
                          fontSize: 12.5,
                          whiteSpace: 'normal',
                          overflowWrap: 'anywhere',
                          wordBreak: 'break-word',
                        }}
                      >
                        <span className="muted">Best resume story to lead with: </span>
                        <strong style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{detail.enrichment.best_resume_story}</strong>
                      </div>
                    )}
                    {(detail.enrichment.known_stacks || []).length > 0 && (
                      <div style={{ marginTop: 8 }} className="chip-list">
                        {(detail.enrichment.known_stacks || []).map((st) => (
                          <span key={`ks-${st}`} className="chip" style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{st}</span>
                        ))}
                      </div>
                    )}
                    {(detail.enrichment.dealbreakers || []).length > 0 && (
                      <div style={{ marginTop: 8, fontSize: 12, color: 'var(--danger)' }}>
                        <strong>Dealbreakers:</strong> {(detail.enrichment.dealbreakers || []).join(' · ')}
                      </div>
                    )}
                    {detail.enrichment.parsed_requirements && (
                      <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)', fontSize: 12 }}>
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 4 }}>Parsed Requirements (deterministic)</div>
                        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 5 }}>
                          <span>Lang: <strong>{detail.enrichment.parsed_requirements.primary_lang || '—'}</strong></span>
                          <span>On-call: <strong>{formatEnumLabel(detail.enrichment.parsed_requirements.oncall_flag || 'no', ONCALL_LABELS)}</strong></span>
                          <span>Education: <strong>{formatEnumLabel(detail.enrichment.parsed_requirements.education_req || 'not_stated', EDUCATION_LABELS)}</strong></span>
                          {detail.enrichment.freshness_flag && <span>Freshness: <strong>{formatEnumLabel(detail.enrichment.freshness_flag, FRESHNESS_LABELS)}</strong></span>}
                          <span>Seen: <strong>×{detail.seen_count ?? 1}</strong>{(detail.repost_count ?? 0) > 0 ? ` (repost ×${detail.repost_count})` : ''}</span>
                        </div>
                        {(detail.enrichment.parsed_requirements.skills_required || []).length > 0 && (
                          <div className="chip-list">
                            {(detail.enrichment.parsed_requirements.skills_required || []).map((sk) => (
                              <span key={`req-${sk}`} className="chip">{sk}</span>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}

                <div className="card" style={{ padding: 14 }}>
                  <div className="card-title" style={{ marginBottom: 8 }}>
                    <span>Match Breakdown</span>
                    <span className="muted">Acceptability Chance: <strong>{detail.match_details.acceptance_score ?? 0}%</strong></span>
                  </div>
                  {detail.match_details.ai_verdict && (
                    <div
                      className={`alert ${detail.match_details.ai_verdict.is_true_match ? 'alert-info' : 'alert-warn'}`}
                      style={{ marginBottom: 10 }}
                    >
                      <strong>
                        Gemini JD Verdict ({detail.match_details.ai_verdict.is_true_match ? 'True Match' : 'Mismatch'} — {detail.match_details.ai_verdict.fit_score}%
                        {detail.match_details.ai_verdict.verification_basis === 'stub_metadata' ? ' · Alert/Title Only' : ''}):
                      </strong>{' '}
                      {detail.match_details.ai_verdict.verdict}
                      <div style={{ marginTop: 4, fontSize: 11.5 }}>
                        Backend Lang: <strong>{detail.match_details.ai_verdict.primary_backend_lang || '—'}</strong> ·
                        Track: <strong>{detail.match_details.ai_verdict.role_track || '—'}</strong> ·
                        YOE: <strong>{detail.match_details.ai_verdict.min_yoe ?? '?'}{detail.match_details.ai_verdict.max_yoe ? `–${detail.match_details.ai_verdict.max_yoe}` : '+'} yrs</strong>
                      </div>
                    </div>
                  )}
                  {(detail.match_details.acceptance_reasons || []).length > 0 && (
                    <div style={{ marginBottom: 8, paddingBottom: 8, borderBottom: '1px solid var(--border)' }}>
                      <div className="muted" style={{ fontWeight: 600, marginBottom: 3 }}>Acceptability Signals</div>
                      {detail.match_details.acceptance_reasons.map((r, i) => (
                        <div key={`acc-${i}`} className="muted" style={{ marginBottom: 3 }}>• {humanizeSignalText(r)}</div>
                      ))}
                    </div>
                  )}
                  {detail.match_details.reasons.map((r, i) => (
                    <div key={i} className="muted" style={{ marginBottom: 4 }}>• {humanizeSignalText(r)}</div>
                  ))}
                  {detail.match_details.matched_skills.length > 0 && (
                    <div style={{ marginTop: 8 }}>
                      <div className="muted" style={{ marginBottom: 4, fontWeight: 600 }}>Matched Skills</div>
                      <div className="chip-list">
                        {detail.match_details.matched_skills.map((s) => (
                          <span key={s} className="chip good">{s}</span>
                        ))}
                      </div>
                    </div>
                  )}
                  {detail.match_details.missing_skills.length > 0 && (
                    <div style={{ marginTop: 8 }}>
                      <div className="muted" style={{ marginBottom: 4, fontWeight: 600 }}>Not Spotted in JD</div>
                      <div className="chip-list">
                        {detail.match_details.missing_skills.map((s) => (
                          <span key={s} className="chip miss">{s}</span>
                        ))}
                      </div>
                    </div>
                  )}
                </div>

                <div className="field-grid">
                  <div className="field">
                    <label>Follow-up Reminder</label>
                    <input type="date" value={followUpDate} onChange={(e) => setFollowUpDate(e.target.value)} />
                  </div>
                  <div className="field">
                    <label>Source / Discovered</label>
                    <div className="muted" style={{ paddingTop: 6 }}>
                      {detail.source} · {formatShortDate(detail.date_posted || detail.discovered_at)}
                      {detail.primary_apply_kind && ` · ${formatEnumLabel(detail.primary_apply_kind, APPLY_KIND_LABELS)}`}
                    </div>
                    {detail.sources && detail.sources.length > 0 && (() => {
                      const prettySource = (src: string, sub?: string | null) => {
                        if (src === 'gmail_alert') {
                          return sub ? `Gmail Alert (${sub.charAt(0).toUpperCase() + sub.slice(1)})` : 'Gmail Alert';
                        }
                        if (src === 'greenhouse') return 'Greenhouse Direct ATS';
                        if (src === 'lever') return 'Lever Direct ATS';
                        if (src === 'ashby') return 'Ashby Direct ATS';
                        if (src === 'smartrecruiters') return 'SmartRecruiters ATS';
                        if (src === 'workable') return 'Workable ATS';
                        if (src === 'recruitee') return 'Recruitee ATS';
                        if (src === 'phenom_official') return 'Phenom → Workday';
                        if (src === 'eightfold_pcsx') return 'Eightfold PCSX';
                        if (src === 'serpapi_workday') return 'SerpApi Workday X-Ray';
                        if (src === 'serpapi_gjobs') return 'SerpApi Google Jobs';
                        if (src === 'jsearch') return 'JSearch (RapidAPI)';
                        return src.replace(/_/g, ' ').replace(/\b\w/g, (m) => m.toUpperCase());
                      };
                      const ordered = [...detail.sources].sort(
                        (a, b) => new Date(a.seen_at).getTime() - new Date(b.seen_at).getTime(),
                      );
                      return (
                        <div style={{ marginTop: 6 }}>
                          <div className="muted" style={{ fontSize: 11, fontWeight: 600, marginBottom: 4 }}>
                            Source Trail
                          </div>
                          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 5, fontSize: 12 }}>
                            {ordered.map((s, idx) => (
                              <React.Fragment key={s.id}>
                                {idx > 0 && <span className="muted">→</span>}
                                <span
                                  className="chip"
                                  title={`Seen at ${new Date(s.seen_at).toLocaleString()}`}
                                >
                                  {idx === 0 ? 'Found via ' : 'Merged with '}
                                  {prettySource(s.source_name, s.sub_source)}
                                </span>
                              </React.Fragment>
                            ))}
                          </div>
                        </div>
                      );
                    })()}
                  </div>
                </div>

                <div className="field">
                  <label>Notes</label>
                  <textarea rows={3} value={jobNotes} onChange={(e) => setJobNotes(e.target.value)} />
                </div>
                <div>
                  <button className="btn btn-sm" onClick={handleSaveJobNotes} disabled={saving}>
                    Save Notes & Follow-up
                  </button>
                </div>

                <div className="field">
                  <label>Job Description Snapshot</label>
                  <div className="jd-box">{decodeJdDisplay(detail.jd_raw)}</div>
                </div>
              </>
            )}

            {tab === 'tailor' && (
              <>
                <div className="alert alert-info">
                  Generates a <strong>strictly grounded</strong> summary, top matching verified bullets, keyword gaps, and cover letter draft. Set <code>LLM_PROVIDER</code> in <code>backend/.env</code> (Gemini / OpenAI / Ollama) to upgrade from the instant local engine.
                </div>
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <button className="btn btn-primary btn-sm" onClick={handleGenerateTailor} disabled={tailoring}>
                    <Sparkles size={14} /> {tailoring ? 'Generating...' : 'Generate Tailored Pack'}
                  </button>
                  <a
                    href={`/api/jobs/${detail.id}/tailored-resume`}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-sm"
                  >
                    <Printer size={14} /> Printable Resume / Save PDF
                  </a>
                </div>

                {tailorPack && (
                  <>
                    <div className="muted">
                      Mode: <strong>{tailorPack.mode === 'llm' ? `LLM (${tailorPack.provider})` : 'Grounded Local Engine'}</strong>
                      {tailorPack.recommended_resume_name ? ` · Recommended base: ${tailorPack.recommended_resume_name}` : ''}
                    </div>
                    {tailorPack.warnings.map((w, i) => (
                      <div key={i} className="alert alert-warn">{w}</div>
                    ))}
                    <div className="card" style={{ padding: 14 }}>
                      <div className="card-title" style={{ marginBottom: 6 }}>Tailored Summary</div>
                      <div style={{ fontSize: 13 }}>{tailorPack.tailored_summary}</div>
                    </div>
                    <div className="card" style={{ padding: 14 }}>
                      <div className="card-title" style={{ marginBottom: 6 }}>Top Matching Verified Bullets</div>
                      <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                        {tailorPack.highlighted_bullets.map((b, i) => (
                          <li key={i} style={{ marginBottom: 5 }}>{b}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="grid-2">
                      <div className="card" style={{ padding: 12 }}>
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 6 }}>Matched JD Keywords</div>
                        <div className="chip-list">
                          {tailorPack.matched_keywords.length > 0
                            ? tailorPack.matched_keywords.map((k) => <span key={k} className="chip good">{k}</span>)
                            : <span className="muted">None detected yet</span>}
                        </div>
                      </div>
                      <div className="card" style={{ padding: 12 }}>
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 6 }}>JD Terms Not in Profile (Verify!)</div>
                        <div className="chip-list">
                          {tailorPack.missing_keywords.length > 0
                            ? tailorPack.missing_keywords.map((k) => <span key={k} className="chip miss">{k}</span>)
                            : <span className="muted">No major tech gaps spotted</span>}
                        </div>
                      </div>
                    </div>
                    <div className="field">
                      <label>Cover Letter / Recruiter Note Draft</label>
                      <textarea rows={9} value={tailorPack.cover_letter} readOnly />
                    </div>
                    <div>
                      <button className="btn btn-primary btn-sm" onClick={handleUseCoverLetter}>
                        Copy to Application Snapshot
                      </button>
                    </div>
                  </>
                )}
              </>
            )}

            {tab === 'application' && (
              <>
                <div className="alert alert-info">
                  Selecting a resume variant saves an immutable snapshot for this job so future edits won&apos;t erase what you actually sent.
                </div>
                <div className="field-grid">
                  <div className="field" style={{ minWidth: 0 }}>
                    <label>Resume Variant Used</label>
                    <select
                      value={resumeId}
                      onChange={(e) => setResumeId(e.target.value === '' ? '' : Number(e.target.value))}
                      style={{ width: '100%', minWidth: 0, textOverflow: 'ellipsis', overflow: 'hidden' }}
                    >
                      <option value="">— None selected —</option>
                      {resumes.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name} {r.file_name ? `(${r.file_name})` : '(no file)'}
                        </option>
                      ))}
                    </select>
                    {resumeId !== '' && (() => {
                      const sel = resumes.find((r) => r.id === Number(resumeId));
                      return sel?.file_name ? (
                        <div className="muted" style={{ fontSize: 11.5, overflowWrap: 'anywhere', wordBreak: 'break-word' }}>
                          File: {sel.file_name}
                        </div>
                      ) : null;
                    })()}
                  </div>
                  <div className="field" style={{ minWidth: 0 }}>
                    <label>Confirmation ID / Ref</label>
                    <input
                      value={confirmationId}
                      onChange={(e) => setConfirmationId(e.target.value)}
                      placeholder="e.g. GH-49281"
                      style={{ width: '100%' }}
                    />
                  </div>
                  <div className="field" style={{ minWidth: 0 }}>
                    <label>Applied Hour (IST, 0–23)</label>
                    <input
                      type="number"
                      min={0}
                      max={23}
                      value={appliedHourIst}
                      onChange={(e) => setAppliedHourIst(e.target.value)}
                      placeholder="Auto from timestamp (e.g. 9)"
                      style={{ width: '100%' }}
                    />
                  </div>
                </div>

                {detail.application?.has_resume_snapshot && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                    <a
                      href={`/api/jobs/${detail.id}/application/resume`}
                      className="btn btn-sm"
                      target="_blank"
                      rel="noreferrer"
                      style={{ maxWidth: '100%', overflowWrap: 'anywhere', wordBreak: 'break-word', whiteSpace: 'normal', textAlign: 'left' }}
                    >
                      <Download size={14} style={{ flexShrink: 0 }} />{' '}
                      <span>Download Snapshot ({detail.application.resume_snapshot_name})</span>
                    </a>
                  </div>
                )}

                <div className="field">
                  <label>Cover Letter / Intro Note</label>
                  <textarea
                    rows={4}
                    value={coverLetter}
                    onChange={(e) => setCoverLetter(e.target.value)}
                    placeholder="Save the cover letter or recruiter message you sent..."
                  />
                </div>

                <div className="field">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <label>Submitted Screening Q&amp;A</label>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setQaPairs((prev) => [...prev, { question: '', answer: '' }])}
                    >
                      <Plus size={13} /> Add Q&amp;A
                    </button>
                  </div>
                  {qaPairs.map((pair, idx) => (
                    <div key={idx} className="card" style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
                      <input
                        placeholder="Question asked"
                        value={pair.question}
                        onChange={(e) => {
                          const next = [...qaPairs];
                          next[idx] = { ...next[idx], question: e.target.value };
                          setQaPairs(next);
                        }}
                      />
                      <textarea
                        rows={2}
                        placeholder="Answer submitted"
                        value={pair.answer}
                        onChange={(e) => {
                          const next = [...qaPairs];
                          next[idx] = { ...next[idx], answer: e.target.value };
                          setQaPairs(next);
                        }}
                      />
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ alignSelf: 'flex-end', color: 'var(--danger)' }}
                        onClick={() => setQaPairs((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>

                <div className="field">
                  <label>Application Notes</label>
                  <textarea rows={2} value={appNotes} onChange={(e) => setAppNotes(e.target.value)} />
                </div>

                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 13, cursor: 'pointer' }}>
                  <input type="checkbox" checked={hadReferral} onChange={(e) => setHadReferral(e.target.checked)} />
                  Applied via employee referral (tracks referral vs direct callback rate)
                </label>

                <div style={{ display: 'flex', gap: 10 }}>
                  <button className="btn" onClick={() => handleSaveApplication(false)} disabled={saving}>
                    Save Draft
                  </button>
                  <button className="btn btn-primary" onClick={() => handleSaveApplication(true)} disabled={saving}>
                    Save &amp; Mark Applied
                  </button>
                </div>
              </>
            )}

            {tab === 'timeline' && (
              <>
                <form onSubmit={handleAddEvent} className="card" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div className="field-grid">
                    <div className="field">
                      <label>Event Type</label>
                      <select value={eventType} onChange={(e) => setEventType(e.target.value)}>
                        <option value="note">Note</option>
                        <option value="email">Email</option>
                        <option value="interview">Interview</option>
                        <option value="applied">Applied</option>
                      </select>
                    </div>
                  </div>
                  <div className="field">
                    <label>Summary</label>
                    <input
                      value={eventSummary}
                      onChange={(e) => setEventSummary(e.target.value)}
                      placeholder="e.g. Recruiter screen scheduled for Friday 3pm"
                    />
                  </div>
                  <button type="submit" className="btn btn-primary btn-sm" style={{ alignSelf: 'flex-start' }}>
                    Log Event
                  </button>
                </form>

                <div>
                  {detail.timeline.map((ev) => (
                    <div key={ev.id} className="timeline-item" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13, textTransform: 'capitalize' }}>{ev.event_type.replace('_', ' ')}</div>
                        <div style={{ fontSize: 13 }}>{ev.summary}</div>
                        <div className="timeline-time">{new Date(ev.occurred_at).toLocaleString()}</div>
                      </div>
                      {confirmDeleteEventId === ev.id ? (
                        <div style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            style={{ padding: '3px 8px', fontSize: 11.5 }}
                            onClick={async () => {
                              try {
                                await api.deleteTimelineEvent(detail.id, ev.id);
                                setConfirmDeleteEventId(null);
                                notify('Timeline event deleted.');
                                await loadDetail();
                              } catch (err) {
                                notify(err instanceof Error ? err.message : 'Failed to delete event', true);
                              }
                            }}
                          >
                            Confirm?
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            style={{ padding: '3px 6px', fontSize: 11.5 }}
                            onClick={() => setConfirmDeleteEventId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          style={{ color: 'var(--danger)', padding: '4px 6px', flexShrink: 0 }}
                          title="Delete timeline event"
                          aria-label="Delete timeline event"
                          onClick={() => setConfirmDeleteEventId(ev.id)}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}

            <div className="drawer-footer-danger">
              {confirmDeleteJob ? (
                <>
                  <span className="muted" style={{ fontSize: 12, marginRight: 'auto' }}>Permanently delete this job record?</span>
                  <button className="btn btn-sm" onClick={() => setConfirmDeleteJob(false)}>
                    Cancel
                  </button>
                  <button className="btn btn-danger btn-sm" onClick={handleDelete}>
                    Confirm Delete
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ color: 'var(--danger)' }}
                  onClick={() => setConfirmDeleteJob(true)}
                >
                  <Trash2 size={14} /> Delete Job
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
