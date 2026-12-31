import React, { useId, useRef, useState } from 'react';
import { UserPlus, X } from 'lucide-react';
import { api } from '../api';
import type { Job, ResumeVariant } from '../types';
import { getIstDateInputPlusDays, IST_OFFSET_MS, toIstFollowUpIso } from '../utils/dates';
import { safeHttpUrl } from '../utils/urls';
import { ModalSheet } from './ModalSheet';

export const APPLICATION_CHANNELS = [
  'Direct ATS',
  'Referral',
  'LinkedIn',
  'Naukri',
  'Indeed',
  'Instahyre',
  'Other',
] as const;
export type ApplicationChannel = (typeof APPLICATION_CHANNELS)[number];

export interface AppliedCaptureDefaults {
  initialHadReferral?: boolean;
  initialChannel?: ApplicationChannel;
  initialNotes?: string;
}

function getCurrentIstHour(): number {
  return new Date(Date.now() + IST_OFFSET_MS).getUTCHours();
}

function detectInitialChannel(job: Job): ApplicationChannel {
  const combined = [job.sub_source, job.ats_type, job.source, job.primary_apply_kind]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();

  if (combined.includes('linkedin')) return 'LinkedIn';
  if (combined.includes('naukri')) return 'Naukri';
  if (combined.includes('indeed')) return 'Indeed';
  if (combined.includes('instahyre')) return 'Instahyre';

  const directAtsList = [
    'greenhouse',
    'lever',
    'ashby',
    'smartrecruiters',
    'workable',
    'recruitee',
    'workday',
    'icims',
    'direct',
    'enterprise',
    'ats',
  ];
  if (directAtsList.some((key) => combined.includes(key))) {
    return 'Direct ATS';
  }
  return 'Other';
}

export function AppliedCaptureModal(props: {
  job: Job;
  resumes: ResumeVariant[];
  initialHadReferral?: boolean;
  initialChannel?: ApplicationChannel;
  initialNotes?: string;
  onClose: () => void;
  onSaved: () => void;
  onSkipSave: (job: Job) => Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}) {
  const {
    job,
    resumes,
    initialHadReferral,
    initialChannel,
    initialNotes,
    onClose,
    onSaved,
    onSkipSave,
    notify,
  } = props;
  const formId = useId();
  const channelLabelId = useId();

  const defaultResumeId = resumes.find((r) => r.is_default)?.id ?? resumes[0]?.id ?? null;
  const resolvedChannel: ApplicationChannel =
    initialChannel ?? (initialHadReferral ? 'Referral' : detectInitialChannel(job));
  const resolvedHadReferral = initialHadReferral ?? resolvedChannel === 'Referral';

  const [resumeId, setResumeId] = useState<string>(defaultResumeId !== null ? String(defaultResumeId) : '');
  const [channel, setChannel] = useState<ApplicationChannel>(resolvedChannel);
  const [hadReferral, setHadReferral] = useState<boolean>(resolvedHadReferral);
  const [istHour, setIstHour] = useState<string>(String(getCurrentIstHour()));
  const [followUpDate, setFollowUpDate] = useState<string>(() => getIstDateInputPlusDays(5));
  const [confirmationId, setConfirmationId] = useState<string>('');
  const [notes, setNotes] = useState<string>(initialNotes ?? '');
  const [showRefStub, setShowRefStub] = useState<boolean>(resolvedHadReferral);
  const [refName, setRefName] = useState<string>('');
  const [refRole, setRefRole] = useState<string>('');
  const [refLinkedin, setRefLinkedin] = useState<string>('');
  const [saving, setSaving] = useState<boolean>(false);
  const [skipping, setSkipping] = useState<boolean>(false);

  const lastNonReferralChannelRef = useRef<ApplicationChannel>(
    resolvedChannel === 'Referral' ? 'Direct ATS' : resolvedChannel,
  );
  const busy = saving || skipping;

  const handleClose = () => {
    if (!busy) onClose();
  };

  const handleSelectChannel = (next: ApplicationChannel) => {
    setChannel(next);
    if (next === 'Referral') {
      setHadReferral(true);
      setShowRefStub(true);
    } else {
      lastNonReferralChannelRef.current = next;
      setHadReferral(false);
    }
  };

  const handleToggleReferral = (checked: boolean) => {
    setHadReferral(checked);
    if (checked) {
      if (channel !== 'Referral') lastNonReferralChannelRef.current = channel;
      setChannel('Referral');
      setShowRefStub(true);
    } else if (channel === 'Referral') {
      setChannel(lastNonReferralChannelRef.current);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const cleanRefLinkedin = refLinkedin.trim();
    if (cleanRefLinkedin && !safeHttpUrl(cleanRefLinkedin)) {
      notify('Referrer LinkedIn URL must start with https:// or http://', true);
      return;
    }
    setSaving(true);
    try {
      const parsedHour = istHour.trim() === '' ? null : Number(istHour);
      const validHour =
        parsedHour !== null && Number.isFinite(parsedHour)
          ? Math.max(0, Math.min(23, Math.trunc(parsedHour)))
          : null;

      await api.saveApplication(job.id, {
        resume_variant_id: resumeId ? Number(resumeId) : null,
        cover_letter: '',
        submitted_qa: [],
        confirmation_id: confirmationId.trim(),
        applied_at: new Date().toISOString(),
        applied_hour_ist: validHour,
        had_referral: hadReferral,
        channel,
        follow_up_at: toIstFollowUpIso(followUpDate),
        notes: notes.trim(),
        mark_applied: true,
      });

      const cleanRefName = refName.trim();
      if (cleanRefName || cleanRefLinkedin || refRole.trim()) {
        try {
          await api.createContact({
            company_id: job.company_id ?? undefined,
            company_name: job.company_name,
            job_id: job.id,
            name: cleanRefName || `${job.company_name} Referral`,
            role: refRole.trim(),
            linkedin_url: cleanRefLinkedin,
            relationship_type: 'referral',
          });
        } catch {
          notify(`Application saved, but could not save referrer stub for ${job.company_name}.`, true);
          onSaved();
          onClose();
          return;
        }
      }

      notify(`Saved application details for ${job.company_name}`);
      onSaved();
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save application details', true);
    } finally {
      setSaving(false);
    }
  };

  const handleSkipSave = async () => {
    if (busy) return;
    setSkipping(true);
    try {
      await onSkipSave(job);
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to mark job as applied', true);
    } finally {
      setSkipping(false);
    }
  };

  return (
    <ModalSheet
      open={true}
      onClose={handleClose}
      size="md"
      title="Log application"
      subtitle={`${job.title} · ${job.company_name}`}
      footer={
        <>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={handleSkipSave}
            disabled={busy}
          >
            {skipping ? 'Marking…' : 'Just mark Applied'}
          </button>
          <div className="rd-sheet-actions-right">
            <button type="button" className="btn btn-sm" onClick={handleClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" form={formId} className="btn btn-primary btn-sm" disabled={busy}>
              {saving ? 'Saving…' : 'Save & Mark Applied'}
            </button>
          </div>
        </>
      }
    >
      <form id={formId} className="rd-sheet-form" onSubmit={handleSave}>
        <div className="rd-sheet-field">
          <span id={channelLabelId} className="rd-field-label">Channel</span>
          <div className="rd-channel-pills" role="group" aria-labelledby={channelLabelId}>
            {APPLICATION_CHANNELS.map((c) => (
              <button
                key={c}
                type="button"
                className={`rd-channel-pill${channel === c ? ' active' : ''}`}
                aria-pressed={channel === c}
                onClick={() => handleSelectChannel(c)}
                disabled={busy}
              >
                {c}
              </button>
            ))}
          </div>
        </div>

        <div className="rd-sheet-field">
          <label htmlFor="rd-apply-resume">Resume used</label>
          <select
            id="rd-apply-resume"
            data-autofocus
            value={resumeId}
            onChange={(e) => setResumeId(e.target.value)}
            disabled={busy}
          >
            <option value="">None / unspecified</option>
            {resumes.map((r) => (
              <option key={r.id} value={String(r.id)}>
                {r.name}
                {r.is_default ? ' (default)' : ''}
              </option>
            ))}
          </select>
        </div>

        <div className="rd-sheet-grid">
          <div className="rd-sheet-field">
            <label htmlFor="rd-apply-hour">Applied hour (IST, 0–23)</label>
            <input
              id="rd-apply-hour"
              type="number"
              min={0}
              max={23}
              step={1}
              value={istHour}
              onChange={(e) => setIstHour(e.target.value)}
              disabled={busy}
            />
          </div>

          <div className="rd-sheet-field">
            <label htmlFor="rd-apply-followup">Follow-up date</label>
            <input
              id="rd-apply-followup"
              type="date"
              value={followUpDate}
              onChange={(e) => setFollowUpDate(e.target.value)}
              disabled={busy}
            />
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <label className="rd-sheet-check" htmlFor="rd-apply-referral">
            <input
              id="rd-apply-referral"
              type="checkbox"
              checked={hadReferral}
              onChange={(e) => handleToggleReferral(e.target.checked)}
              disabled={busy}
            />
            <span>Submitted with a referral</span>
          </label>
          {!hadReferral && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minHeight: 28, fontSize: 12 }}
              onClick={() => setShowRefStub((v) => !v)}
              disabled={busy}
            >
              {showRefStub ? <X size={12} aria-hidden="true" /> : <UserPlus size={12} aria-hidden="true" />}
              {showRefStub ? 'Hide Referrer' : '+ Add Referrer'}
            </button>
          )}
        </div>

        {(hadReferral || showRefStub) && (
          <div className="rd-inset" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div className="muted" style={{ fontSize: 12, fontWeight: 600 }}>
              Referrer Quick-Stub (optional)
            </div>
            <div className="rd-sheet-grid">
              <div className="rd-sheet-field">
                <label htmlFor="rd-apply-ref-name">Referrer Name</label>
                <input
                  id="rd-apply-ref-name"
                  type="text"
                  placeholder="Optional name"
                  value={refName}
                  onChange={(e) => setRefName(e.target.value)}
                  disabled={busy}
                />
              </div>
              <div className="rd-sheet-field">
                <label htmlFor="rd-apply-ref-role">Referrer Role</label>
                <input
                  id="rd-apply-ref-role"
                  type="text"
                  placeholder="e.g. SDE-3 / EM"
                  value={refRole}
                  onChange={(e) => setRefRole(e.target.value)}
                  disabled={busy}
                />
              </div>
            </div>
            <div className="rd-sheet-field">
              <label htmlFor="rd-apply-ref-linkedin">Referrer LinkedIn URL</label>
              <input
                id="rd-apply-ref-linkedin"
                type="url"
                placeholder="https://linkedin.com/in/..."
                value={refLinkedin}
                onChange={(e) => setRefLinkedin(e.target.value)}
                disabled={busy}
              />
            </div>
          </div>
        )}

        <div className="rd-sheet-field">
          <label htmlFor="rd-apply-confirm">Confirmation ID (optional)</label>
          <input
            id="rd-apply-confirm"
            type="text"
            placeholder="e.g. REQ-49201 or portal receipt ID"
            value={confirmationId}
            onChange={(e) => setConfirmationId(e.target.value)}
            disabled={busy}
          />
        </div>

        <div className="rd-sheet-field">
          <label htmlFor="rd-apply-notes">Short note (optional)</label>
          <textarea
            id="rd-apply-notes"
            rows={2}
            placeholder="Tailoring tweak, referrer context, or portal quirk…"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            disabled={busy}
          />
        </div>
      </form>
    </ModalSheet>
  );
}
