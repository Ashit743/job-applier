import React, { useId, useRef, useState } from 'react';
import { api } from '../api';
import type { Job, ResumeVariant } from '../types';
import { IST_OFFSET_MS, toIstFollowUpIso } from '../utils/dates';
import { ModalSheet } from './ModalSheet';

const CHANNELS = ['Direct ATS', 'Referral', 'LinkedIn', 'Naukri', 'Indeed', 'Instahyre', 'Other'] as const;
type Channel = (typeof CHANNELS)[number];

function getNowIst(): Date {
  return new Date(Date.now() + IST_OFFSET_MS);
}

function getCurrentIstHour(): number {
  return getNowIst().getUTCHours();
}

function getFollowUpDatePlusDays(days: number): string {
  const target = new Date(getNowIst().getTime() + days * 24 * 60 * 60 * 1000);
  const yyyy = target.getUTCFullYear();
  const mm = String(target.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(target.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function detectInitialChannel(job: Job): Channel {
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

function formatNotesWithChannel(rawNotes: string, channel: Channel): string {
  const trimmed = rawNotes.trim();
  if (/\[Channel:\s*[^\]]+\]/i.test(trimmed)) return trimmed;
  return trimmed ? `[Channel: ${channel}]\n${trimmed}` : `[Channel: ${channel}]`;
}

export function AppliedCaptureModal(props: {
  job: Job;
  resumes: ResumeVariant[];
  onClose: () => void;
  onSaved: () => void;
  onSkipSave: (job: Job) => Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}) {
  const { job, resumes, onClose, onSaved, onSkipSave, notify } = props;
  const formId = useId();
  const channelLabelId = useId();

  const defaultResumeId = resumes.find((r) => r.is_default)?.id ?? resumes[0]?.id ?? null;
  const detectedChannel = detectInitialChannel(job);

  const [resumeId, setResumeId] = useState<string>(defaultResumeId !== null ? String(defaultResumeId) : '');
  const [channel, setChannel] = useState<Channel>(detectedChannel);
  const [hadReferral, setHadReferral] = useState<boolean>(false);
  const [istHour, setIstHour] = useState<string>(String(getCurrentIstHour()));
  const [followUpDate, setFollowUpDate] = useState<string>(() => getFollowUpDatePlusDays(5));
  const [confirmationId, setConfirmationId] = useState<string>('');
  const [notes, setNotes] = useState<string>('');
  const [saving, setSaving] = useState<boolean>(false);
  const [skipping, setSkipping] = useState<boolean>(false);

  const lastNonReferralChannelRef = useRef<Channel>(detectedChannel === 'Referral' ? 'Direct ATS' : detectedChannel);
  const busy = saving || skipping;

  const handleClose = () => {
    if (!busy) onClose();
  };

  const handleSelectChannel = (next: Channel) => {
    setChannel(next);
    if (next === 'Referral') {
      setHadReferral(true);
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
    } else if (channel === 'Referral') {
      setChannel(lastNonReferralChannelRef.current);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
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
        follow_up_at: toIstFollowUpIso(followUpDate),
        notes: formatNotesWithChannel(notes, channel),
        mark_applied: true,
      });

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
            {CHANNELS.map((c) => (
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

        <div className="rd-sheet-field">
          <label htmlFor="rd-apply-confirm">Confirmation ID (optional)</label>
          <input
            id="rd-apply-confirm"
            data-autofocus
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
            placeholder="Referrer name, tailoring tweak, or portal quirk…"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            disabled={busy}
          />
        </div>
      </form>
    </ModalSheet>
  );
}
