import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '../api';
import { ATS_TYPES, JOB_STATUSES, type AtsType, type JobStatus, type WorkMode } from '../types';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface Props {
  onClose: () => void;
  onCreated: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function AddJobModal({ onClose, onCreated, notify }: Props) {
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
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const firstInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const prevFocused = document.activeElement as HTMLElement | null;
    firstInputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const focusables = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
          (el) => el.offsetParent !== null,
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (e.shiftKey) {
          if (!active || active === first || !dialogRef.current.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !dialogRef.current.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      if (prevFocused && prevFocused.isConnected) prevFocused.focus();
    };
  }, [onClose]);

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
    <div className="backdrop" onClick={onClose}>
      <div ref={dialogRef} tabIndex={-1} className="modal" role="dialog" aria-modal="true" aria-label="Add Job Posting" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>Add Job Posting</h2>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="field">
            <label>Job URL *</label>
            <input
              ref={firstInputRef}
              type="text"
              placeholder="https://boards.greenhouse.io/... or LinkedIn / Instahyre / Workday URL"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              onBlur={handleUrlBlur}
              required
            />
          </div>
          <div className="field-grid">
            <div className="field">
              <label>Company *</label>
              <input value={companyName} onChange={(e) => setCompanyName(e.target.value)} placeholder="Acme Corp" required />
            </div>
            <div className="field">
              <label>Role Title *</label>
              <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Backend Engineer" required />
            </div>
          </div>
          <div className="field-grid">
            <div className="field">
              <label>Location</label>
              <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Bengaluru / Remote" />
            </div>
            <div className="field">
              <label>Work Mode</label>
              <select value={workMode} onChange={(e) => setWorkMode(e.target.value as WorkMode | '')}>
                <option value="">Auto-detect</option>
                <option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option>
                <option value="onsite">Onsite</option>
              </select>
            </div>
            <div className="field">
              <label>Compensation</label>
              <input value={salaryText} onChange={(e) => setSalaryText(e.target.value)} placeholder="25-35 LPA or $140k" />
            </div>
          </div>
          <div className="field-grid">
            <div className="field">
              <label>ATS / Platform</label>
              <select value={atsType} onChange={(e) => setAtsType(e.target.value as AtsType | '')}>
                <option value="">Auto-detect from URL</option>
                {ATS_TYPES.map((a) => (
                  <option key={a} value={a}>{a}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Initial Status</label>
              <select value={status} onChange={(e) => setStatus(e.target.value as JobStatus)}>
                {JOB_STATUSES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Tags (comma separated)</label>
              <input value={tagsCsv} onChange={(e) => setTagsCsv(e.target.value)} placeholder="referral, priority" />
            </div>
          </div>
          <div className="field">
            <label>Job Description Snapshot (recommended for match scoring)</label>
            <textarea
              rows={5}
              value={jdRaw}
              onChange={(e) => setJdRaw(e.target.value)}
              placeholder="Paste the full job description here so it's saved even after the posting closes..."
            />
          </div>
          <div className="field">
            <label>Notes</label>
            <textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Any context, referral name, deadline..." />
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 6 }}>
            <button type="button" className="btn" onClick={onClose}>Cancel</button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? 'Saving...' : 'Save Job'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
