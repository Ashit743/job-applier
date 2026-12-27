import React, { useId, useState } from 'react';
import { api } from '../api';
import { ATS_TYPES, JOB_STATUSES, type AtsType, type JobStatus, type WorkMode } from '../types';
import { getAtsLabel, getStatusMeta } from '../utils/jobMeta';
import { ModalSheet } from './ModalSheet';

interface Props {
  onClose: () => void;
  onCreated: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function AddJobModal({ onClose, onCreated, notify }: Props) {
  const formId = useId();
  const idPrefix = useId();
  const [url, setUrl] = useState('');
  const [companyName, setCompanyName] = useState('');
  const [title, setTitle] = useState('');
  const [location, setLocation] = useState('');
  const [workMode, setWorkMode] = useState<WorkMode | ''>('');
  const [salaryText, setSalaryText] = useState('');
  const [atsType, setAtsType] = useState<AtsType | ''>('');
  const [status, setStatus] = useState<JobStatus>('discovered');
  const [tagsCsv, setTagsCsv] = useState('');
  const [jdRaw, setJdRaw] = useState('');
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);

  const handleClose = () => {
    if (!saving) onClose();
  };

  const handleUrlBlur = async () => {
    if (!url.trim() || atsType) return;
    try {
      const res = await api.detectAts(url.trim());
      if (res.ats_type) setAtsType(res.ats_type as AtsType);
    } catch {
      // ignore preview error
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (!url.trim() || !companyName.trim() || !title.trim()) {
      notify('URL, company name, and job title are required.', true);
      return;
    }
    setSaving(true);
    try {
      await api.createJob({
        url: url.trim(),
        company_name: companyName.trim(),
        title: title.trim(),
        location: location.trim(),
        work_mode: workMode || undefined,
        salary_text: salaryText.trim(),
        ats_type: atsType || undefined,
        status,
        tags_csv: tagsCsv.trim(),
        jd_raw: jdRaw.trim(),
        notes: notes.trim(),
        source: 'manual',
      });
      notify('Job added to tracker.');
      onCreated();
      onClose();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add job', true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalSheet
      open={true}
      onClose={handleClose}
      size="lg"
      title="Add Job Posting"
      subtitle="Save a posting URL and optional JD snapshot for match scoring."
      footer={
        <>
          <span className="rd-muted" style={{ fontSize: 12 }}>Fields marked * are required</span>
          <div className="rd-sheet-actions-right">
            <button type="button" className="btn btn-sm" onClick={handleClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" form={formId} className="btn btn-primary btn-sm" disabled={saving}>
              {saving ? 'Saving…' : 'Save Job'}
            </button>
          </div>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="rd-compact-form">
        <div className="rd-sheet-field">
          <label htmlFor={`${idPrefix}-url`}>Job URL *</label>
          <input
            id={`${idPrefix}-url`}
            data-autofocus
            type="text"
            placeholder="https://boards.greenhouse.io/... or LinkedIn / Instahyre / Workday URL"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            onBlur={handleUrlBlur}
            disabled={saving}
            required
          />
        </div>

        <div className="rd-form-grid-2">
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-company`}>Company *</label>
            <input
              id={`${idPrefix}-company`}
              value={companyName}
              onChange={(e) => setCompanyName(e.target.value)}
              placeholder="Acme Corp"
              disabled={saving}
              required
            />
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-title`}>Role Title *</label>
            <input
              id={`${idPrefix}-title`}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Backend Engineer"
              disabled={saving}
              required
            />
          </div>
        </div>

        <div className="rd-form-grid-3">
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-location`}>Location</label>
            <input
              id={`${idPrefix}-location`}
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              placeholder="Bengaluru / Remote"
              disabled={saving}
            />
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-mode`}>Work Mode</label>
            <select
              id={`${idPrefix}-mode`}
              value={workMode}
              onChange={(e) => setWorkMode(e.target.value as WorkMode | '')}
              disabled={saving}
            >
              <option value="">Auto-detect</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">Onsite</option>
            </select>
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-salary`}>Compensation</label>
            <input
              id={`${idPrefix}-salary`}
              value={salaryText}
              onChange={(e) => setSalaryText(e.target.value)}
              placeholder="25-35 LPA or $140k"
              disabled={saving}
            />
          </div>
        </div>

        <div className="rd-form-grid-3">
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-ats`}>ATS / Platform</label>
            <select
              id={`${idPrefix}-ats`}
              value={atsType}
              onChange={(e) => setAtsType(e.target.value as AtsType | '')}
              disabled={saving}
            >
              <option value="">Auto-detect from URL</option>
              {ATS_TYPES.map((a) => (
                <option key={a} value={a}>
                  {getAtsLabel(a)}
                </option>
              ))}
            </select>
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-status`}>Initial Status</label>
            <select
              id={`${idPrefix}-status`}
              value={status}
              onChange={(e) => setStatus(e.target.value as JobStatus)}
              disabled={saving}
            >
              {JOB_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {getStatusMeta(s).label}
                </option>
              ))}
            </select>
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-tags`}>Tags (comma separated)</label>
            <input
              id={`${idPrefix}-tags`}
              value={tagsCsv}
              onChange={(e) => setTagsCsv(e.target.value)}
              placeholder="referral, priority"
              disabled={saving}
            />
          </div>
        </div>

        <div className="rd-form-grid-split">
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-jd`}>Job Description Snapshot</label>
            <textarea
              id={`${idPrefix}-jd`}
              rows={4}
              value={jdRaw}
              onChange={(e) => setJdRaw(e.target.value)}
              placeholder="Paste the full JD so it stays saved even after the posting closes…"
              disabled={saving}
            />
          </div>
          <div className="rd-sheet-field">
            <label htmlFor={`${idPrefix}-notes`}>Notes</label>
            <textarea
              id={`${idPrefix}-notes`}
              rows={4}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Context, referral name, deadline…"
              disabled={saving}
            />
          </div>
        </div>
      </form>
    </ModalSheet>
  );
}
