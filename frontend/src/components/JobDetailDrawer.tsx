import React, { useEffect, useId, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Clock, Download, ExternalLink, Plus, Printer, Send, Sparkles, Trash2, X } from 'lucide-react';
import { api } from '../api';
import {
  JOB_STATUSES,
  type Contact,
  type Job,
  type JobDetail,
  type JobStatus,
  type QAPair,
  type ResumeVariant,
  type TailorPack,
} from '../types';
import { useApplyReturnPrompt } from '../hooks/useApplyReturnPrompt';
import { safeHttpUrl } from '../utils/urls';
import { formatShortDate, formatAge, getIstFollowUpIsoPlusDays, toIstFollowUpIso, IST_OFFSET_MS } from '../utils/dates';
import { getScoreBadgeStyle, getStatusMeta, normalizeJdToParagraphs } from '../utils/jobMeta';
import { buildReferralDmTemplate, copyTextToClipboard, openReferralSearch } from '../utils/referral';
import { AppliedCaptureModal, type AppliedCaptureDefaults } from './AppliedCaptureModal';
import { CompanyReferrersPanel } from './CompanyReferrersPanel';
import { InlineConfirm } from './InlineConfirm';
import { getFocusableElements, useBodyScrollLock } from './ModalSheet';
import { AtsBadge } from './StatusBadge';
import { TabBar, getTabId, getTabPanelId } from './Tabs';
import {
  INSUFFICIENT_JD_MESSAGE,
  JobDecisionStrip,
  getJobJdLength,
  isThinJdStackClaim,
} from './job/JobDecisionStrip';
import { ThinJdCallout } from './job/ThinJdCallout';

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

function cssVar(token: string): string {
  return token.startsWith('var(') ? token : `var(${token})`;
}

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

function toIstDateInput(raw: string | null | undefined): string {
  if (!raw) return '';
  const ts = new Date(raw).getTime();
  if (Number.isNaN(ts)) return raw.slice(0, 10);
  return new Date(ts + IST_OFFSET_MS).toISOString().slice(0, 10);
}

interface Props {
  jobId: number;
  resumes: ResumeVariant[];
  contacts?: Contact[];
  queueIds?: number[];
  onNavigateJob?: (jobId: number) => void;
  onClose: () => void;
  onChanged: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function JobDetailDrawer({
  jobId,
  resumes,
  contacts = [],
  queueIds = [],
  onNavigateJob,
  onClose,
  onChanged,
  notify,
}: Props) {
  const idPrefix = useId();
  const titleId = `${idPrefix}-drawer-title`;
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<'overview' | 'tailor' | 'application' | 'timeline'>('overview');
  const [tailorPack, setTailorPack] = useState<TailorPack | null>(null);
  const [tailoring, setTailoring] = useState(false);
  const [showAppliedModal, setShowAppliedModal] = useState(false);
  const [appliedDefaults, setAppliedDefaults] = useState<AppliedCaptureDefaults | undefined>(undefined);
  const [expandRefForm, setExpandRefForm] = useState(false);
  const detailSeqRef = useRef(0);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const prevBtnRef = useRef<HTMLButtonElement | null>(null);
  const nextBtnRef = useRef<HTMLButtonElement | null>(null);

  const applyPrompt = useApplyReturnPrompt({
    jobs: detail ? [detail] : [],
  });

  useBodyScrollLock(true);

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
      setFollowUpDate(toIstDateInput(data.follow_up_at));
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

  // Keep keyboard focus inside the drawer when Next/Prev disables at queue boundaries
  useEffect(() => {
    const active = document.activeElement;
    if (active === prevBtnRef.current && prevJobId === null) {
      (nextJobId !== null ? nextBtnRef.current : closeBtnRef.current)?.focus();
    } else if (active === nextBtnRef.current && nextJobId === null) {
      (prevJobId !== null ? prevBtnRef.current : closeBtnRef.current)?.focus();
    }
  }, [prevJobId, nextJobId]);

  useEffect(() => {
    setTailorPack(null);
    setShowAppliedModal(false);
    setAppliedDefaults(undefined);
    setExpandRefForm(false);
    void loadDetail();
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
      if (e.isComposing || showAppliedModal) return;
      if (e.key === 'Tab' && drawerRef.current) {
        const focusables = getFocusableElements(drawerRef.current);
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
        if (drawerRef.current?.querySelector('[data-inline-confirm-open="true"]')) {
          return;
        }
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.repeat) return;
      if (
        tag === 'input' ||
        tag === 'textarea' ||
        tag === 'select' ||
        target?.isContentEditable ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      ) {
        return;
      }
      const kl = e.key.toLowerCase();
      if ((kl === 'j' || e.key === 'ArrowRight') && nextJobId !== null && onNavigateJob) {
        e.preventDefault();
        onNavigateJob(nextJobId);
      } else if ((kl === 'k' || e.key === 'ArrowLeft') && prevJobId !== null && onNavigateJob) {
        e.preventDefault();
        onNavigateJob(prevJobId);
      } else if (kl === 's' && detail && detail.id === jobId && !loading) {
        e.preventDefault();
        const isShort = detail.status === 'shortlisted' || detail.status === 'tailored';
        void handleStatusChange(isShort ? 'discovered' : 'shortlisted');
      } else if (kl === 'x' && detail && detail.id === jobId && !loading) {
        e.preventDefault();
        void handleStatusChange('skipped');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail, jobId, loading, prevJobId, nextJobId, onNavigateJob, onClose, showAppliedModal]);

  const openAppliedModal = (defaults?: AppliedCaptureDefaults) => {
    setAppliedDefaults(defaults);
    setShowAppliedModal(true);
  };

  const handleStatusChange = async (newStatus: JobStatus) => {
    if (!detail) return;
    if (
      newStatus === 'applied' &&
      (detail.status === 'discovered' ||
        detail.status === 'shortlisted' ||
        detail.status === 'tailored' ||
        detail.status === 'referral_requested')
    ) {
      openAppliedModal(
        detail.status === 'referral_requested'
          ? { initialHadReferral: true, initialChannel: 'Referral' }
          : undefined,
      );
      return;
    }
    const payload: Partial<Job> = { status: newStatus };
    if (detail.status === 'skipped' && newStatus !== 'skipped') {
      payload.skip_reason = '';
    }
    try {
      await api.updateJob(detail.id, payload);
      notify(`Status updated to ${getStatusMeta(newStatus).label}`);
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Status update failed', true);
    }
  };

  const handleAskReferral = async () => {
    if (!detail) return;
    openReferralSearch(detail);
    const copied = await copyTextToClipboard(buildReferralDmTemplate(detail));
    try {
      await api.updateJob(detail.id, { status: 'referral_requested' });
      setExpandRefForm(true);
      notify(
        copied
          ? 'Moved to Asked for Referral (+3d follow-up). DM copied — add a referrer stub below.'
          : 'Moved to Asked for Referral (+3d follow-up). Add a referrer stub below.',
      );
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update status', true);
    }
  };

  const handleNudgeReferral = async () => {
    if (!detail) return;
    try {
      await api.updateJob(detail.id, { follow_up_at: getIstFollowUpIsoPlusDays(2) });
      try {
        await api.addTimelineEvent(detail.id, 'follow_up', 'Nudged referral follow-up by +2d');
      } catch {
        // non-blocking
      }
      notify(`Snoozed referral follow-up for ${detail.company_name} by +2d.`);
      await loadDetail();
      onChanged();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to nudge follow-up', true);
    }
  };

  const handleSaveJobNotes = async () => {
    if (!detail) return;
    setSaving(true);
    try {
      await api.updateJob(detail.id, {
        notes: jobNotes,
        follow_up_at: followUpDate ? toIstFollowUpIso(followUpDate) : null,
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
        follow_up_at: followUpDate ? toIstFollowUpIso(followUpDate) : null,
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

  const jdLen = detail ? getJobJdLength(detail) : 0;
  const isThinJd = detail !== null && jdLen < 300;
  const applyUrl = detail ? safeHttpUrl(detail.apply_url || detail.canonical_url) : null;
  const statusMeta = detail ? getStatusMeta(detail.status) : null;
  const companyContacts = (() => {
    if (!detail) return [];
    const key = (detail.company_name || '').trim().toLowerCase();
    const byId = new Map<number, Contact>();
    for (const c of contacts) {
      if (key && (c.company_name || '').trim().toLowerCase() === key) byId.set(c.id, c);
    }
    for (const c of detail.contacts || []) byId.set(c.id, c);
    return Array.from(byId.values());
  })();
  const accScore = detail ? (detail.match_details?.acceptance_score ?? detail.match_score) : 0;
  const scoreTooltip = detail
    ? [
        `Best Chance: ${accScore}%`,
        `Rule: ${detail.match_details?.rule_score ?? detail.match_score}%`,
        detail.match_details?.ai_verdict
          ? `AI: ${detail.match_details.ai_verdict.is_true_match ? 'Match' : 'Mismatch'} (${detail.match_details.ai_verdict.fit_score}%)`
          : null,
        `Freshness: ${detail.enrichment?.freshness_flag ? formatEnumLabel(detail.enrichment.freshness_flag, FRESHNESS_LABELS) : formatAge(detail.date_posted || detail.discovered_at)}`,
      ]
        .filter(Boolean)
        .join(' · ')
    : '';

  const intelItems = detail?.enrichment
    ? [
        {
          key: 'comp',
          label: 'SDE-2 Comp',
          node: (
            <>
              <strong>{detail.enrichment.comp_band_lpa || 'Not benchmarked'}</strong>{' '}
              {detail.enrichment.comp_source === 'est_band' && <span className="muted">(Est.)</span>}
              {detail.enrichment.comp_source === 'jd_listed' && <span className="muted">(JD)</span>}
            </>
          ),
        },
        {
          key: 'notice',
          label: 'Notice Period',
          node: (
            <strong style={{ color: detail.enrichment.notice_flag === 'immediate_30d' ? 'var(--danger)' : 'var(--text)' }}>
              {detail.enrichment.notice_flag === 'immediate_30d'
                ? '≤30d / Immediate?'
                : detail.enrichment.notice_flag === 'standard_60d_ok'
                  ? '60–90d OK'
                  : 'Not stated'}
            </strong>
          ),
        },
        ...(detail.enrichment.team_domain
          ? [{ key: 'domain', label: 'Team Domain', node: <strong>{detail.enrichment.team_domain}</strong> }]
          : []),
        ...(detail.enrichment.interview_style
          ? [{ key: 'interview', label: 'Interview Style', node: <strong>{detail.enrichment.interview_style}</strong> }]
          : []),
      ]
    : [];

  const filteredReasons = detail
    ? (() => {
        const raw = detail.match_details.reasons || [];
        if (!isThinJd) return { reasons: raw, suppressed: false };
        const kept = raw.filter((r) => !isThinJdStackClaim(r));
        return { reasons: kept, suppressed: kept.length < raw.length };
      })()
    : { reasons: [] as string[], suppressed: false };

  const jdParagraphs = detail ? normalizeJdToParagraphs(detail.jd_raw || '') : [];

  return (
    <div
      className="drawer-backdrop"
      style={{ zIndex: 'var(--z-drawer, 60)' as unknown as number }}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={drawerRef}
        tabIndex={-1}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="drawer-head">
          <div style={{ minWidth: 0 }}>
            {detail ? (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                  <AtsBadge ats={detail.ats_type} />
                  {statusMeta && (
                    <span
                      className={statusMeta.badgeClass}
                      data-kind={detail.status}
                      style={{
                        background: cssVar(statusMeta.softVar),
                        color: cssVar(statusMeta.colorVar),
                      }}
                    >
                      {statusMeta.label}
                    </span>
                  )}
                  <span
                    className="score-pill tabular"
                    title={scoreTooltip}
                    style={getScoreBadgeStyle(accScore, detail.match_details?.blocked)}
                  >
                    {detail.match_details?.blocked ? 'Blocked' : `${accScore}% Chance`}
                  </span>
                </div>
                <h2 id={titleId} style={{ margin: 0, fontSize: 19 }}>
                  {detail.title}
                  {loading && detail.id !== jobId && (
                    <span className="muted" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
                      Loading next…
                    </span>
                  )}
                </h2>
                <div className="muted" style={{ marginTop: 2 }}>
                  {[
                    detail.company_name,
                    detail.location || '',
                    detail.work_mode !== 'unknown' ? detail.work_mode : '',
                    detail.salary_text || '',
                    `Fit ${detail.match_score}%`,
                    detail.company_type === 'gcc'
                      ? 'GCC'
                      : detail.company_type === 'established_product'
                        ? 'Established Product'
                        : detail.company_type === 'early_or_unverified'
                          ? 'Unverified / Early'
                          : detail.company_type === 'service_suspect'
                            ? 'Service?'
                            : '',
                    detail.enrichment?.healthcare_edge ? 'Healthcare Edge' : '',
                    detail.listing_closed ? 'Listing Closed' : detail.is_active === false ? 'Closed' : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </div>
              </>
            ) : (
              <h2 id={titleId} style={{ margin: 0, fontSize: 16 }}>Loading job…</h2>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            {queueIds.length > 1 && queueIndex >= 0 && onNavigateJob && (
              <>
                <span className="muted tabular" style={{ fontSize: 11.5, marginRight: 2 }}>
                  {queueIndex + 1}/{queueIds.length}
                </span>
                <button
                  ref={prevBtnRef}
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ minWidth: 28, minHeight: 28, width: 28, height: 28, padding: 0, display: 'inline-grid', placeItems: 'center' }}
                  disabled={prevJobId === null}
                  onClick={() => prevJobId !== null && onNavigateJob(prevJobId)}
                  title="Previous job (K or ←)"
                  aria-label="Previous job"
                >
                  <ChevronLeft size={16} />
                </button>
                <button
                  ref={nextBtnRef}
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ minWidth: 28, minHeight: 28, width: 28, height: 28, padding: 0, display: 'inline-grid', placeItems: 'center' }}
                  disabled={nextJobId === null}
                  onClick={() => nextJobId !== null && onNavigateJob(nextJobId)}
                  title="Next job (J or →)"
                  aria-label="Next job"
                >
                  <ChevronRight size={16} />
                </button>
              </>
            )}
            <button
              ref={closeBtnRef}
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minWidth: 30, minHeight: 30, width: 30, height: 30, padding: 0, display: 'inline-grid', placeItems: 'center' }}
              onClick={onClose}
              aria-label="Close job drawer"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        {!detail ? (
          <div className="drawer-body muted">Loading details...</div>
        ) : (
          <div
            className="drawer-body"
            style={loading && detail.id !== jobId ? { opacity: 0.65, transition: 'opacity 0.12s' } : undefined}
          >
            {/* Quick action bar */}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <select
                aria-label="Job status"
                value={detail.status}
                onChange={(e) => void handleStatusChange(e.target.value as JobStatus)}
                style={{ fontWeight: 500, height: 32 }}
              >
                {JOB_STATUSES.map((s) => (
                  <option key={s} value={s}>{getStatusMeta(s).label}</option>
                ))}
              </select>
              {applyUrl ? (
                <a
                  href={applyUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn btn-primary btn-sm"
                  style={{ minHeight: 28 }}
                  onClick={() => applyPrompt.trackExternalApply(detail)}
                >
                  <ExternalLink size={14} aria-hidden="true" /> Open Posting
                </a>
              ) : (
                <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} disabled title="No valid posting URL">
                  <ExternalLink size={14} aria-hidden="true" /> Open Posting
                </button>
              )}
              <button
                type="button"
                className="btn btn-sm"
                style={{ minHeight: 28 }}
                onClick={() => void handleAskReferral()}
                title="Open LinkedIn search, copy DM template, and move to Asked for Referral (+3d follow-up)"
              >
                <Send size={12} aria-hidden="true" /> {detail.status === 'referral_requested' ? 'Asked Referral' : 'Ask Referral'}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                style={{ minHeight: 28 }}
                onClick={() => openAppliedModal()}
              >
                Record Application
              </button>
            </div>

            {applyPrompt.promptJob && applyPrompt.promptJob.id === detail.id && (
              <div
                role="status"
                aria-live="polite"
                style={{
                  padding: '9px 12px',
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
                <span>Did you submit your application to <strong>{detail.company_name}</strong>?</span>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    style={{ minHeight: 28 }}
                    onClick={() => {
                      applyPrompt.dismissPrompt();
                      openAppliedModal();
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

            {detail.status === 'referral_requested' && (
              <div
                role="region"
                aria-label="Referral follow-up actions"
                style={{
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
                  Waiting on referral{detail.follow_up_at ? ` · Due ${formatShortDate(detail.follow_up_at)}` : ''}
                </span>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    style={{ minHeight: 28 }}
                    onClick={() =>
                      openAppliedModal({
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
                    onClick={() => {
                      if (applyUrl) window.open(applyUrl, '_blank', 'noopener,noreferrer');
                      openAppliedModal({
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
                    onClick={() => void handleNudgeReferral()}
                  >
                    <Clock size={12} aria-hidden="true" /> Nudge (+2d)
                  </button>
                </div>
              </div>
            )}

            <TabBar
              idPrefix={idPrefix}
              ariaLabel="Job detail sections"
              activeId={tab}
              onChange={setTab}
              items={[
                { id: 'overview', label: 'Overview & JD' },
                { id: 'tailor', label: 'Tailor' },
                { id: 'application', label: 'Application Snapshot' },
                { id: 'timeline', label: `Timeline (${detail.timeline.length})` },
              ]}
            />

            {tab === 'overview' && (
              <div
                id={getTabPanelId(idPrefix, 'overview')}
                role="tabpanel"
                aria-labelledby={getTabId(idPrefix, 'overview')}
                style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
              >
                <JobDecisionStrip
                  job={detail}
                  resumes={resumes}
                  onUpdated={async () => {
                    await loadDetail();
                    onChanged();
                  }}
                  notify={notify}
                />

                {isThinJd && (
                  <ThinJdCallout
                    jobId={detail.id}
                    jdLen={jdLen}
                    isClosed={detail.is_active === false}
                    onUpdated={async () => {
                      await loadDetail();
                      onChanged();
                    }}
                    notify={notify}
                  />
                )}

                <CompanyReferrersPanel
                  key={`${detail.id}-${expandRefForm ? 'open' : 'closed'}`}
                  job={detail}
                  contacts={companyContacts}
                  defaultShowForm={expandRefForm}
                  allowQuickStub
                  compact
                  onSaved={async () => {
                    await loadDetail();
                    onChanged();
                  }}
                  notify={notify}
                />

                {detail.enrichment && (
                  <div className="rd-inset">
                    <div
                      className="card-title"
                      style={{ marginBottom: 10, fontSize: 13.5, flexWrap: 'wrap', gap: 8 }}
                    >
                      <span>Role &amp; Company Intelligence</span>
                      <span
                        className="badge"
                        style={{
                          whiteSpace: 'nowrap',
                          flexShrink: 0,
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
                        {detail.enrichment.jd_completeness === 'full'
                          ? 'Full JD'
                          : detail.enrichment.jd_completeness === 'teaser'
                            ? 'Teaser JD'
                            : 'Short JD'}
                      </span>
                    </div>
                    <div
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
                        gap: '10px 16px',
                        fontSize: 12.5,
                      }}
                    >
                      {intelItems.map((item, idx) => {
                        const isOrphanLast = intelItems.length % 2 === 1 && idx === intelItems.length - 1;
                        return (
                          <div
                            key={item.key}
                            style={isOrphanLast ? { gridColumn: '1 / -1' } : undefined}
                          >
                            <div className="muted" style={{ fontSize: 11 }}>{item.label}</div>
                            {item.node}
                          </div>
                        );
                      })}
                    </div>
                    {detail.enrichment.best_resume_story && (
                      <div
                        style={{
                          marginTop: 10,
                          paddingTop: 8,
                          borderTop: '1px solid var(--border)',
                          fontSize: 12.5,
                          whiteSpace: 'normal',
                          overflowWrap: 'anywhere',
                          wordBreak: 'break-word',
                        }}
                      >
                        <span className="muted">Best resume story to lead with: </span>
                        <strong style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>
                          {detail.enrichment.best_resume_story}
                        </strong>
                      </div>
                    )}
                    {(detail.enrichment.known_stacks || []).length > 0 && (
                      <div style={{ marginTop: 8 }} className="chip-list">
                        {(detail.enrichment.known_stacks || []).map((st) => (
                          <span key={`ks-${st}`} className="chip" style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>
                            {st}
                          </span>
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
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 4 }}>
                          Parsed Requirements (deterministic)
                        </div>
                        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
                          <span>Lang: <strong>{isThinJd ? 'Pending full JD' : detail.enrichment.parsed_requirements.primary_lang || '—'}</strong></span>
                          <span>On-call: <strong>{formatEnumLabel(detail.enrichment.parsed_requirements.oncall_flag || 'no', ONCALL_LABELS)}</strong></span>
                          <span>Education: <strong>{formatEnumLabel(detail.enrichment.parsed_requirements.education_req || 'not_stated', EDUCATION_LABELS)}</strong></span>
                          {detail.enrichment.freshness_flag && (
                            <span>Freshness: <strong>{formatEnumLabel(detail.enrichment.freshness_flag, FRESHNESS_LABELS)}</strong></span>
                          )}
                          <span>
                            Seen: <strong>×{detail.seen_count ?? 1}</strong>
                            {(detail.repost_count ?? 0) > 0 ? ` (repost ×${detail.repost_count})` : ''}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                <div className="rd-inset">
                  <div className="card-title" style={{ marginBottom: 8, flexWrap: 'wrap', gap: 8 }}>
                    <span>Match Breakdown</span>
                    <span className="muted tabular">
                      Chance: <strong>{accScore}%</strong> · Fit: <strong>{detail.match_score}%</strong>
                    </span>
                  </div>
                  {(detail.match_details.acceptance_reasons || []).length > 0 && (
                    <div style={{ marginBottom: 8, paddingBottom: 8, borderBottom: '1px solid var(--border)' }}>
                      <div className="muted" style={{ fontWeight: 600, marginBottom: 3 }}>
                        Acceptability Signals
                      </div>
                      {detail.match_details.acceptance_reasons.map((r, i) => (
                        <div key={`acc-${i}`} className="muted" style={{ marginBottom: 3 }}>
                          • {humanizeSignalText(r)}
                        </div>
                      ))}
                    </div>
                  )}
                  {filteredReasons.suppressed && (
                    <div className="muted" style={{ marginBottom: 6, color: 'var(--warning)' }}>
                      • {INSUFFICIENT_JD_MESSAGE}
                    </div>
                  )}
                  {filteredReasons.reasons.map((r, i) => (
                    <div key={i} className="muted" style={{ marginBottom: 4 }}>
                      • {humanizeSignalText(r)}
                    </div>
                  ))}
                </div>

                <div className="field-grid">
                  <div className="field">
                    <label htmlFor="drw-followup">Follow-up Reminder</label>
                    <input
                      id="drw-followup"
                      type="date"
                      value={followUpDate}
                      onChange={(e) => setFollowUpDate(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <span style={{ fontSize: 12, fontWeight: 500, color: 'var(--text-muted)' }}>
                      Source / Discovered
                    </span>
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
                                <span className="chip" title={`Seen at ${new Date(s.seen_at).toLocaleString()}`}>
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
                  <label htmlFor="drw-notes">Notes</label>
                  <textarea
                    id="drw-notes"
                    rows={3}
                    value={jobNotes}
                    onChange={(e) => setJobNotes(e.target.value)}
                  />
                </div>
                <div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ minHeight: 28 }}
                    onClick={handleSaveJobNotes}
                    disabled={saving}
                  >
                    {saving ? 'Saving…' : 'Save Notes & Follow-up'}
                  </button>
                </div>

                <div className="field">
                  <span style={{ fontSize: 12, fontWeight: 500, color: 'var(--text-muted)' }}>
                    Job Description Snapshot
                  </span>
                  <div className="jd-box">
                    {jdParagraphs.length === 0
                      ? 'No JD text saved yet.'
                      : jdParagraphs.map((p, idx) => (
                          <p key={idx} style={{ margin: idx === jdParagraphs.length - 1 ? 0 : '0 0 10px' }}>
                            {p}
                          </p>
                        ))}
                  </div>
                </div>
              </div>
            )}

            {tab === 'tailor' && (
              <div
                id={getTabPanelId(idPrefix, 'tailor')}
                role="tabpanel"
                aria-labelledby={getTabId(idPrefix, 'tailor')}
                style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
              >
                <div className="rd-inset" style={{ fontSize: 12.5 }}>
                  <div>
                    Generates a <strong>strictly grounded</strong> summary, matching verified bullets, keyword gaps, and a cover letter draft using your selected template or LLM.
                  </div>
                  <details style={{ marginTop: 6 }}>
                    <summary className="muted" style={{ cursor: 'pointer', fontSize: 12 }}>
                      Engine setup hint
                    </summary>
                    <div className="muted" style={{ marginTop: 4, fontSize: 12 }}>
                      Set <code>LLM_PROVIDER</code> in <code>backend/.env</code> (Gemini / OpenAI / Ollama) to upgrade from the instant <strong>Local template</strong> engine.
                    </div>
                  </details>
                </div>
                <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    style={{ minHeight: 28 }}
                    onClick={handleGenerateTailor}
                    disabled={tailoring}
                  >
                    <Sparkles size={14} /> {tailoring ? 'Generating…' : 'Generate Tailored Pack'}
                  </button>
                  <a
                    href={`/api/jobs/${detail.id}/tailored-resume`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="btn btn-sm"
                    style={{ minHeight: 28 }}
                  >
                    <Printer size={14} /> Printable Resume / Save PDF
                  </a>
                </div>

                {tailorPack && (
                  <>
                    <div className="muted" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <span className="badge rd-chip-neutral" style={{ fontSize: 'var(--text-xs)' }}>
                        {tailorPack.mode === 'llm' ? `LLM (${tailorPack.provider})` : 'Local template'}
                      </span>
                      {tailorPack.recommended_resume_name ? `Recommended base: ${tailorPack.recommended_resume_name}` : ''}
                    </div>
                    {tailorPack.warnings.map((w, i) => (
                      <div key={i} className="alert alert-warn">{w}</div>
                    ))}
                    <div className="rd-inset">
                      <div className="card-title" style={{ marginBottom: 6 }}>Tailored Summary</div>
                      <div style={{ fontSize: 13 }}>{tailorPack.tailored_summary}</div>
                    </div>
                    <div className="rd-inset">
                      <div className="card-title" style={{ marginBottom: 6 }}>Top Matching Verified Bullets</div>
                      <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                        {tailorPack.highlighted_bullets.map((b, i) => (
                          <li key={i} style={{ marginBottom: 5 }}>{b}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="grid-2">
                      <div className="rd-inset">
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 6 }}>Matched JD Keywords</div>
                        <div className="chip-list">
                          {tailorPack.matched_keywords.length > 0
                            ? tailorPack.matched_keywords.map((k) => <span key={k} className="chip good">{k}</span>)
                            : <span className="muted">None detected yet</span>}
                        </div>
                      </div>
                      <div className="rd-inset">
                        <div className="muted" style={{ fontWeight: 600, marginBottom: 6 }}>JD Terms Not in Profile (Verify!)</div>
                        <div className="chip-list">
                          {tailorPack.missing_keywords.length > 0
                            ? tailorPack.missing_keywords.map((k) => <span key={k} className="chip miss">{k}</span>)
                            : <span className="muted">No major tech gaps spotted</span>}
                        </div>
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor="drw-cover-readonly">Cover Letter / Recruiter Note Draft</label>
                      <textarea id="drw-cover-readonly" rows={9} value={tailorPack.cover_letter} readOnly />
                    </div>
                    <div>
                      <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} onClick={handleUseCoverLetter}>
                        Copy to Application Snapshot
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}

            {tab === 'application' && (
              <div
                id={getTabPanelId(idPrefix, 'application')}
                role="tabpanel"
                aria-labelledby={getTabId(idPrefix, 'application')}
                style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
              >
                <div className="alert alert-info">
                  Selecting a resume variant saves an immutable snapshot for this job so future edits won&apos;t erase what you actually sent.
                </div>
                <div className="field-grid">
                  <div className="field" style={{ minWidth: 0 }}>
                    <label htmlFor="drw-resume">Resume Variant Used</label>
                    <select
                      id="drw-resume"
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
                    <label htmlFor="drw-confirm-id">Confirmation ID / Ref</label>
                    <input
                      id="drw-confirm-id"
                      value={confirmationId}
                      onChange={(e) => setConfirmationId(e.target.value)}
                      placeholder="e.g. GH-49281"
                      style={{ width: '100%' }}
                    />
                  </div>
                  <div className="field" style={{ minWidth: 0 }}>
                    <label htmlFor="drw-applied-hour">Applied Hour (IST, 0–23)</label>
                    <input
                      id="drw-applied-hour"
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
                      rel="noopener noreferrer"
                      style={{
                        minHeight: 28,
                        maxWidth: '100%',
                        overflowWrap: 'anywhere',
                        wordBreak: 'break-word',
                        whiteSpace: 'normal',
                        textAlign: 'left',
                      }}
                    >
                      <Download size={14} style={{ flexShrink: 0 }} />{' '}
                      <span>Download Snapshot ({detail.application.resume_snapshot_name})</span>
                    </a>
                  </div>
                )}

                <div className="field">
                  <label htmlFor="drw-cover-letter">Cover Letter / Intro Note</label>
                  <textarea
                    id="drw-cover-letter"
                    rows={4}
                    value={coverLetter}
                    onChange={(e) => setCoverLetter(e.target.value)}
                    placeholder="Save the cover letter or recruiter message you sent..."
                  />
                </div>

                <div className="field">
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span style={{ fontSize: 12, fontWeight: 500, color: 'var(--text-muted)' }}>
                      Submitted Screening Q&amp;A
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      style={{ minHeight: 28 }}
                      onClick={() => setQaPairs((prev) => [...prev, { question: '', answer: '' }])}
                    >
                      <Plus size={13} /> Add Q&amp;A
                    </button>
                  </div>
                  {qaPairs.map((pair, idx) => (
                    <div key={idx} className="card" style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
                      <input
                        aria-label={`Screening question ${idx + 1}`}
                        placeholder="Question asked"
                        value={pair.question}
                        onChange={(e) => {
                          const next = [...qaPairs];
                          next[idx] = { ...next[idx], question: e.target.value };
                          setQaPairs(next);
                        }}
                      />
                      <textarea
                        aria-label={`Screening answer ${idx + 1}`}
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
                        style={{ alignSelf: 'flex-end', color: 'var(--danger)', minHeight: 28 }}
                        onClick={() => setQaPairs((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>

                <div className="field">
                  <label htmlFor="drw-app-notes">Application Notes</label>
                  <textarea
                    id="drw-app-notes"
                    rows={2}
                    value={appNotes}
                    onChange={(e) => setAppNotes(e.target.value)}
                  />
                </div>

                <label
                  htmlFor="drw-had-referral"
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 13, cursor: 'pointer' }}
                >
                  <input
                    id="drw-had-referral"
                    type="checkbox"
                    checked={hadReferral}
                    onChange={(e) => setHadReferral(e.target.checked)}
                  />
                  Applied via employee referral (tracks referral vs direct callback rate)
                </label>

                <div style={{ display: 'flex', gap: 10 }}>
                  <button type="button" className="btn" onClick={() => void handleSaveApplication(false)} disabled={saving}>
                    Save Draft
                  </button>
                  <button type="button" className="btn btn-primary" onClick={() => void handleSaveApplication(true)} disabled={saving}>
                    Save &amp; Mark Applied
                  </button>
                </div>
              </div>
            )}

            {tab === 'timeline' && (
              <div
                id={getTabPanelId(idPrefix, 'timeline')}
                role="tabpanel"
                aria-labelledby={getTabId(idPrefix, 'timeline')}
                style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
              >
                <form onSubmit={handleAddEvent} className="rd-inset" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div className="field-grid">
                    <div className="field">
                      <label htmlFor="drw-event-type">Event Type</label>
                      <select
                        id="drw-event-type"
                        value={eventType}
                        onChange={(e) => setEventType(e.target.value)}
                      >
                        <option value="note">Note</option>
                        <option value="email">Email</option>
                        <option value="interview">Interview</option>
                        <option value="applied">Applied</option>
                      </select>
                    </div>
                  </div>
                  <div className="field">
                    <label htmlFor="drw-event-summary">Summary</label>
                    <input
                      id="drw-event-summary"
                      value={eventSummary}
                      onChange={(e) => setEventSummary(e.target.value)}
                      placeholder="e.g. Recruiter screen scheduled for Friday 3pm"
                    />
                  </div>
                  <button type="submit" className="btn btn-primary btn-sm" style={{ alignSelf: 'flex-start', minHeight: 28 }}>
                    Log Event
                  </button>
                </form>

                <div>
                  {detail.timeline.map((ev) => (
                    <div
                      key={ev.id}
                      className="timeline-item"
                      style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13, textTransform: 'capitalize' }}>
                          {ev.event_type.replace('_', ' ')}
                        </div>
                        <div style={{ fontSize: 13 }}>{ev.summary}</div>
                        <div className="timeline-time">{new Date(ev.occurred_at).toLocaleString()}</div>
                      </div>
                      <InlineConfirm
                        label={<Trash2 size={13} />}
                        confirmLabel="Delete"
                        variant="ghost"
                        size="sm"
                        ariaLabel="Delete timeline event"
                        title="Delete timeline event"
                        onConfirm={async () => {
                          try {
                            await api.deleteTimelineEvent(detail.id, ev.id);
                            notify('Timeline event deleted.');
                            await loadDetail();
                          } catch (err) {
                            notify(err instanceof Error ? err.message : 'Failed to delete event', true);
                          }
                        }}
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="drawer-footer-danger">
              <InlineConfirm
                label={
                  <>
                    <Trash2 size={14} /> Delete Job
                  </>
                }
                confirmLabel="Confirm Delete"
                variant="danger"
                size="sm"
                ariaLabel="Delete this job"
                onConfirm={handleDelete}
              />
            </div>
          </div>
        )}
      </div>

      {showAppliedModal && detail && (
        <AppliedCaptureModal
          job={detail}
          resumes={resumes}
          initialHadReferral={appliedDefaults?.initialHadReferral}
          initialChannel={appliedDefaults?.initialChannel}
          initialNotes={appliedDefaults?.initialNotes}
          onClose={() => {
            setShowAppliedModal(false);
            setAppliedDefaults(undefined);
          }}
          onSaved={async () => {
            await loadDetail();
            onChanged();
          }}
          onSkipSave={async (j) => {
            await api.updateJob(j.id, { status: 'applied' });
            notify(`Marked ${j.company_name} — ${j.title} as Applied.`);
            await loadDetail();
            onChanged();
          }}
          notify={notify}
        />
      )}
    </div>
  );
}
