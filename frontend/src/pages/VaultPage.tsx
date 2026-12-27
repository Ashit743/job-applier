import React, { useEffect, useId, useRef, useState } from 'react';
import { Download, Eye, EyeOff, Plus, Star, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import type { AnswerBankItem, Profile, ResumeVariant } from '../types';
import { InlineConfirm } from '../components/InlineConfirm';
import { safeHttpUrl } from '../utils/urls';

export type VaultSubTab = 'profile' | 'resumes' | 'answers';

interface Props {
  profile: Profile | null;
  resumes: ResumeVariant[];
  answers: AnswerBankItem[];
  embedded?: boolean;
  subTab?: VaultSubTab;
  onSubTabChange?: (tab: VaultSubTab) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

const joinCsv = (arr: string[]) => arr.join(', ');
const splitCsv = (str: string) =>
  str
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

const srOnlyStyle: React.CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0, 0, 0, 0)',
  whiteSpace: 'nowrap',
  border: 0,
};

function maskEmail(raw: string): string {
  const trimmed = (raw || '').trim();
  const at = trimmed.indexOf('@');
  if (at <= 0) return trimmed ? '•••' : '';
  return `${trimmed[0]}***@${trimmed.slice(at + 1)}`;
}

function maskPhone(raw: string): string {
  const digits = (raw || '').replace(/\D/g, '');
  if (!digits) return raw ? '•••' : '';
  const tail = digits.slice(-4);
  return `••••••${tail}`;
}

export function VaultPage({
  profile,
  resumes,
  answers,
  embedded = false,
  subTab: controlledSubTab,
  onSubTabChange,
  onRefresh,
  notify,
}: Props) {
  const idPrefix = useId();
  const [localSubTab, setLocalSubTab] = useState<VaultSubTab>(controlledSubTab ?? 'profile');
  useEffect(() => {
    if (controlledSubTab) setLocalSubTab(controlledSubTab);
  }, [controlledSubTab]);
  const subTab = onSubTabChange && controlledSubTab ? controlledSubTab : localSubTab;
  const setSubTab = (tab: VaultSubTab) => {
    setLocalSubTab(tab);
    onSubTabChange?.(tab);
  };
  const [form, setForm] = useState<Profile | null>(profile);
  const [skillsText, setSkillsText] = useState('');
  const [rolesText, setRolesText] = useState('');
  const [locsText, setLocsText] = useState('');
  const [isDirty, setIsDirty] = useState(false);
  const isDirtyRef = useRef(false);
  const [savingProfile, setSavingProfile] = useState(false);
  const [showPii, setShowPii] = useState(false);

  // Resume form
  const [rvName, setRvName] = useState('');
  const [rvFocus, setRvFocus] = useState('');
  const [rvNotes, setRvNotes] = useState('');
  const [rvDefault, setRvDefault] = useState(false);
  const [expandedNoteIds, setExpandedNoteIds] = useState<Set<number>>(() => new Set());
  const [focusedUploadId, setFocusedUploadId] = useState<number | null>(null);

  // Answer bank form
  const [ansQ, setAnsQ] = useState('');
  const [ansKw, setAnsKw] = useState('');
  const [ansCategory, setAnsCategory] = useState('general');
  const [ansText, setAnsText] = useState('');

  const markDirty = () => {
    if (!isDirtyRef.current) {
      isDirtyRef.current = true;
      setIsDirty(true);
    }
  };

  const updateForm = (patch: Partial<Profile>) => {
    markDirty();
    setForm((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  useEffect(() => {
    if (profile && !isDirtyRef.current) {
      setForm(profile);
      setSkillsText(joinCsv(profile.skills));
      setRolesText(joinCsv(profile.target_roles));
      setLocsText(joinCsv(profile.preferred_locations));
    }
  }, [profile]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form) return;
    setSavingProfile(true);
    try {
      const saved = await api.updateProfile({
        ...form,
        skills: splitCsv(skillsText),
        target_roles: splitCsv(rolesText),
        preferred_locations: splitCsv(locsText),
        blocked_companies: form.blocked_companies ?? profile?.blocked_companies ?? [],
      });
      isDirtyRef.current = false;
      setIsDirty(false);
      setForm(saved);
      setSkillsText(joinCsv(saved.skills));
      setRolesText(joinCsv(saved.target_roles));
      setLocsText(joinCsv(saved.preferred_locations));
      notify('Profile saved & jobs re-scored!');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save profile', true);
    } finally {
      setSavingProfile(false);
    }
  };

  const toggleWorkMode = (mode: string) => {
    if (!form) return;
    const exists = form.work_modes.includes(mode);
    updateForm({
      work_modes: exists ? form.work_modes.filter((m) => m !== mode) : [...form.work_modes, mode],
    });
  };

  const handleCreateResume = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rvName.trim()) return;
    try {
      await api.createResume({
        name: rvName.trim(),
        role_focus: rvFocus.trim(),
        notes: rvNotes.trim(),
        is_default: rvDefault,
      });
      setRvName('');
      setRvFocus('');
      setRvNotes('');
      setRvDefault(false);
      notify('Resume variant added. Upload your PDF file next.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add resume variant', true);
    }
  };

  const handleUploadFile = async (id: number, file: File | undefined) => {
    if (!file) return;
    try {
      await api.uploadResumeFile(id, file);
      notify(`Uploaded ${file.name}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Upload failed', true);
    }
  };

  const toggleNoteExpanded = (id: number) => {
    setExpandedNoteIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleCreateAnswer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ansQ.trim()) return;
    try {
      await api.createAnswer({
        question: ansQ.trim(),
        keywords_csv: ansKw.trim(),
        category: ansCategory,
        answer: ansText.trim(),
      });
      setAnsQ('');
      setAnsKw('');
      setAnsText('');
      notify('Answer added to bank.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save answer', true);
    }
  };

  const handleInlineAnswerSave = async (item: AnswerBankItem, newAnswer: string) => {
    try {
      await api.updateAnswer(item.id, { answer: newAnswer });
      notify('Answer updated.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Update failed', true);
    }
  };

  const handleDeleteResume = async (rv: ResumeVariant) => {
    try {
      await api.deleteResume(rv.id);
      notify('Deleted.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to delete resume', true);
    }
  };

  const handleDeleteAnswer = async (item: AnswerBankItem) => {
    try {
      await api.deleteAnswer(item.id);
      notify('Answer removed.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to delete answer', true);
    }
  };

  return (
    <div className={embedded ? 'rd-embedded' : undefined} style={embedded ? { display: 'flex', flexDirection: 'column', gap: 14 } : undefined}>
      <div
        className="tabs"
        role="tablist"
        aria-label="Profile and vault sections"
        style={embedded ? { marginBottom: 0 } : undefined}
      >
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'profile'}
          aria-controls={`${idPrefix}-panel-profile`}
          id={`${idPrefix}-tab-profile`}
          className={`tab-btn ${subTab === 'profile' ? 'active' : ''}`}
          onClick={() => setSubTab('profile')}
        >
          Candidate Profile &amp; Preferences
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'resumes'}
          aria-controls={`${idPrefix}-panel-resumes`}
          id={`${idPrefix}-tab-resumes`}
          className={`tab-btn ${subTab === 'resumes' ? 'active' : ''}`}
          onClick={() => setSubTab('resumes')}
        >
          Resume Vault ({resumes.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'answers'}
          aria-controls={`${idPrefix}-panel-answers`}
          id={`${idPrefix}-tab-answers`}
          className={`tab-btn ${subTab === 'answers' ? 'active' : ''}`}
          onClick={() => setSubTab('answers')}
        >
          Answer Bank ({answers.length})
        </button>
      </div>

      {subTab === 'profile' && form && (
        <form
          id={`${idPrefix}-panel-profile`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-profile`}
          onSubmit={handleSaveProfile}
          style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
        >
          <div className="card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', marginBottom: 12 }}>
              <h3 className="card-title" style={{ margin: 0 }}>Identity &amp; Links</h3>
              {(form.email || form.phone) && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  aria-pressed={showPii}
                  aria-label={showPii ? 'Mask email and phone' : 'Reveal email and phone for editing'}
                  onClick={() => setShowPii((v) => !v)}
                  style={{ minHeight: 28, padding: '0 10px', fontSize: 12 }}
                >
                  {showPii ? <EyeOff size={13} /> : <Eye size={13} />}
                  {showPii ? 'Hide contact info' : 'Reveal & edit contact info'}
                </button>
              )}
            </div>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-full-name`}>Full Name</label>
                <input id={`${idPrefix}-full-name`} value={form.full_name} onChange={(e) => updateForm({ full_name: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-email`}>Email</label>
                {!showPii && form.email ? (
                  <div
                    style={{
                      height: 'var(--control-h)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '0 12px',
                      border: '1px solid var(--border)',
                      borderRadius: 10,
                      background: 'var(--surface-alt)',
                      fontSize: 13,
                      color: 'var(--text-muted)',
                    }}
                    aria-label="Masked email address"
                  >
                    <span>{maskEmail(form.email)}</span>
                  </div>
                ) : (
                  <input id={`${idPrefix}-email`} type="email" value={form.email} onChange={(e) => updateForm({ email: e.target.value })} />
                )}
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-phone`}>Phone</label>
                {!showPii && form.phone ? (
                  <div
                    style={{
                      height: 'var(--control-h)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '0 12px',
                      border: '1px solid var(--border)',
                      borderRadius: 10,
                      background: 'var(--surface-alt)',
                      fontSize: 13,
                      color: 'var(--text-muted)',
                    }}
                    aria-label="Masked phone number"
                  >
                    <span>{maskPhone(form.phone)}</span>
                  </div>
                ) : (
                  <input id={`${idPrefix}-phone`} value={form.phone} onChange={(e) => updateForm({ phone: e.target.value })} />
                )}
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-location`}>Current Location</label>
                <input id={`${idPrefix}-location`} value={form.location} onChange={(e) => updateForm({ location: e.target.value })} placeholder="Bengaluru, India" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-linkedin`}>LinkedIn URL</label>
                <input id={`${idPrefix}-linkedin`} value={form.linkedin_url} onChange={(e) => updateForm({ linkedin_url: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-github`}>GitHub URL</label>
                <input id={`${idPrefix}-github`} value={form.github_url} onChange={(e) => updateForm({ github_url: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-portfolio`}>Portfolio / Website</label>
                <input id={`${idPrefix}-portfolio`} value={form.portfolio_url} onChange={(e) => updateForm({ portfolio_url: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-company`}>Current Company</label>
                <input id={`${idPrefix}-company`} value={form.current_company} onChange={(e) => updateForm({ current_company: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-title`}>Current Title</label>
                <input id={`${idPrefix}-title`} value={form.current_title} onChange={(e) => updateForm({ current_title: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-auth`}>Work Authorization</label>
                <input id={`${idPrefix}-auth`} value={form.work_authorization} onChange={(e) => updateForm({ work_authorization: e.target.value })} placeholder="Authorized to work in India" />
              </div>
            </div>
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor={`${idPrefix}-headline`}>Headline</label>
              <input id={`${idPrefix}-headline`} value={form.headline} onChange={(e) => updateForm({ headline: e.target.value })} placeholder="Backend & Full-Stack Engineer" />
            </div>
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor={`${idPrefix}-summary`}>Short Summary / Elevator Pitch</label>
              <textarea id={`${idPrefix}-summary`} rows={3} value={form.summary} onChange={(e) => updateForm({ summary: e.target.value })} />
            </div>
            <div style={{ display: 'flex', gap: 18, marginTop: 12, flexWrap: 'wrap' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', minHeight: 28 }}>
                <input type="checkbox" checked={form.requires_sponsorship} onChange={(e) => updateForm({ requires_sponsorship: e.target.checked })} />
                Requires visa sponsorship
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', minHeight: 28 }}>
                <input type="checkbox" checked={form.willing_to_relocate} onChange={(e) => updateForm({ willing_to_relocate: e.target.checked })} />
                Willing to relocate
              </label>
            </div>
          </div>

          <div className="card">
            <h3 className="card-title">Scoring &amp; Matching Preferences</h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-yoe`}>Years of Experience</label>
                <input
                  id={`${idPrefix}-yoe`}
                  type="number"
                  step="0.5"
                  value={form.years_experience ?? ''}
                  onChange={(e) => updateForm({ years_experience: e.target.value === '' ? null : Number(e.target.value) })}
                />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-notice`}>Notice Period</label>
                <input id={`${idPrefix}-notice`} value={form.notice_period} onChange={(e) => updateForm({ notice_period: e.target.value })} placeholder="30 days / Immediate" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-target-roles`}>Target Roles (comma separated)</label>
                <input id={`${idPrefix}-target-roles`} value={rolesText} onChange={(e) => { markDirty(); setRolesText(e.target.value); }} placeholder="Backend Engineer, Software Engineer, Full Stack Engineer" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-skills`}>Core Skills (comma separated)</label>
                <input id={`${idPrefix}-skills`} value={skillsText} onChange={(e) => { markDirty(); setSkillsText(e.target.value); }} placeholder="Python, TypeScript, React, FastAPI, PostgreSQL" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-locs`}>Preferred Locations (comma separated)</label>
                <input id={`${idPrefix}-locs`} value={locsText} onChange={(e) => { markDirty(); setLocsText(e.target.value); }} placeholder="Bengaluru, Remote, Hyderabad" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-blocked-summary`}>Blocked Companies</label>
                <div
                  id={`${idPrefix}-blocked-summary`}
                  style={{
                    minHeight: 'var(--control-h)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    flexWrap: 'wrap',
                    padding: '6px 12px',
                    overflowWrap: 'anywhere',
                    border: '1px solid var(--border)',
                    borderRadius: 10,
                    background: 'var(--surface-alt)',
                    fontSize: 12.5,
                  }}
                >
                  <span className="muted">
                    <strong>{(form.blocked_companies ?? []).length}</strong> blocked{' '}
                    {(form.blocked_companies ?? []).length === 1 ? 'company' : 'companies'} configured
                  </span>
                  <a href="#/settings/blocklist" style={{ fontWeight: 500 }}>
                    Manage in Blocklist &rarr;
                  </a>
                </div>
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-salary-min`}>Minimum Expected Compensation</label>
                <input
                  id={`${idPrefix}-salary-min`}
                  type="number"
                  value={form.salary_min ?? ''}
                  onChange={(e) => updateForm({ salary_min: e.target.value === '' ? null : Number(e.target.value) })}
                />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-salary-currency`}>Currency</label>
                <input id={`${idPrefix}-salary-currency`} value={form.salary_currency} onChange={(e) => updateForm({ salary_currency: e.target.value })} placeholder="INR / USD" />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 14, marginTop: 12, alignItems: 'center', flexWrap: 'wrap' }}>
              <span className="muted" style={{ fontWeight: 600 }}>Preferred Work Modes:</span>
              {['remote', 'hybrid', 'onsite'].map((m) => (
                <label key={m} style={{ display: 'flex', alignItems: 'center', gap: 5, textTransform: 'capitalize', cursor: 'pointer', minHeight: 28 }}>
                  <input type="checkbox" checked={form.work_modes.includes(m)} onChange={() => toggleWorkMode(m)} />
                  {m}
                </label>
              ))}
            </div>
          </div>

          <div className="card">
            <h3 className="card-title">Optional EEO Defaults</h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-gender`}>Gender</label>
                <input id={`${idPrefix}-gender`} value={form.gender} onChange={(e) => updateForm({ gender: e.target.value })} placeholder="Prefer not to say" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-ethnicity`}>Ethnicity</label>
                <input id={`${idPrefix}-ethnicity`} value={form.ethnicity} onChange={(e) => updateForm({ ethnicity: e.target.value })} placeholder="Optional" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-veteran`}>Veteran Status</label>
                <input id={`${idPrefix}-veteran`} value={form.veteran_status} onChange={(e) => updateForm({ veteran_status: e.target.value })} placeholder="Optional" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-disability`}>Disability Status</label>
                <input id={`${idPrefix}-disability`} value={form.disability_status} onChange={(e) => updateForm({ disability_status: e.target.value })} placeholder="Optional" />
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <button type="submit" className="btn btn-primary" disabled={savingProfile}>
              {savingProfile ? 'Saving & Re-scoring...' : 'Save Profile & Re-score Jobs'}
            </button>
            {isDirty && <span className="muted" style={{ fontSize: 12.5 }}>Unsaved changes</span>}
          </div>
        </form>
      )}

      {subTab === 'resumes' && (
        <div
          id={`${idPrefix}-panel-resumes`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-resumes`}
          style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
        >
          <form onSubmit={handleCreateResume} className="card">
            <h3 className="card-title">Create Resume Variant</h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-rv-name`}>Variant Name *</label>
                <input id={`${idPrefix}-rv-name`} value={rvName} onChange={(e) => setRvName(e.target.value)} placeholder="Backend Python v2" required />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-rv-focus`}>Role Focus</label>
                <input id={`${idPrefix}-rv-focus`} value={rvFocus} onChange={(e) => setRvFocus(e.target.value)} placeholder="Backend / Distributed Systems" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-rv-notes`}>Notes</label>
                <input id={`${idPrefix}-rv-notes`} value={rvNotes} onChange={(e) => setRvNotes(e.target.value)} placeholder="Highlights API scaling metrics" />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 14, alignItems: 'center', marginTop: 12, flexWrap: 'wrap' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', minHeight: 28 }}>
                <input type="checkbox" checked={rvDefault} onChange={(e) => setRvDefault(e.target.checked)} />
                Set as default resume
              </label>
              <button type="submit" className="btn btn-primary btn-sm">
                <Plus size={14} /> Add Variant
              </button>
            </div>
          </form>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style={{ maxWidth: 460 }}>Name</th>
                  <th>Role Focus</th>
                  <th>File</th>
                  <th style={{ width: 240 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {resumes.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="empty-state">No resume variants yet.</td>
                  </tr>
                ) : (
                  resumes.map((rv) => {
                    const isExpanded = expandedNoteIds.has(rv.id);
                    const needsToggle = Boolean(rv.notes && (rv.notes.length > 100 || rv.notes.includes('\n')));
                    const downloadHref =
                      rv.has_file && typeof window !== 'undefined'
                        ? safeHttpUrl(new URL(`/api/resumes/${rv.id}/download`, window.location.origin).toString())
                        : null;
                    const uploadInputId = `${idPrefix}-upload-${rv.id}`;
                    return (
                      <tr key={rv.id}>
                        <td style={{ maxWidth: 460, minWidth: 200 }}>
                          <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span>{rv.name}</span>
                            {rv.is_default && <span className="badge" style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)' }}>Default</span>}
                          </div>
                          {rv.notes && (
                            <div style={{ marginTop: 2 }}>
                              <div
                                className="muted"
                                style={
                                  isExpanded
                                    ? { whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12.5 }
                                    : {
                                        display: '-webkit-box',
                                        WebkitLineClamp: 2,
                                        WebkitBoxOrient: 'vertical',
                                        overflow: 'hidden',
                                        wordBreak: 'break-word',
                                        fontSize: 12.5,
                                      }
                                }
                              >
                                {rv.notes}
                              </div>
                              {needsToggle && (
                                <button
                                  type="button"
                                  className="btn-link"
                                  aria-expanded={isExpanded}
                                  aria-label={`${isExpanded ? 'Show less' : 'Show full'} notes for ${rv.name}`}
                                  onClick={() => toggleNoteExpanded(rv.id)}
                                  style={{ fontSize: 11.5, marginTop: 2, minHeight: 24, padding: 0 }}
                                >
                                  {isExpanded ? 'Show less' : 'Show full'}
                                </button>
                              )}
                            </div>
                          )}
                        </td>
                        <td>{rv.role_focus || '—'}</td>
                        <td className="muted">
                          {rv.has_file && rv.file_name
                            ? `${rv.file_name} (${Math.max(1, Math.round((rv.file_size || 0) / 1024))} KB)`
                            : 'No file uploaded'}
                        </td>
                        <td>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <label
                              htmlFor={uploadInputId}
                              className="btn btn-sm"
                              style={{
                                cursor: 'pointer',
                                position: 'relative',
                                minHeight: 28,
                                boxShadow: focusedUploadId === rv.id ? 'var(--focus-ring)' : undefined,
                                borderColor: focusedUploadId === rv.id ? 'var(--primary)' : undefined,
                              }}
                            >
                              <Upload size={13} /> Upload
                              <input
                                id={uploadInputId}
                                type="file"
                                accept=".pdf,.doc,.docx,.txt,.md"
                                aria-label={`Upload resume file for ${rv.name}`}
                                style={srOnlyStyle}
                                onFocus={() => setFocusedUploadId(rv.id)}
                                onBlur={() => setFocusedUploadId((curr) => (curr === rv.id ? null : curr))}
                                onChange={(e) => {
                                  const f = e.currentTarget.files?.[0];
                                  e.currentTarget.value = '';
                                  void handleUploadFile(rv.id, f);
                                }}
                              />
                            </label>
                            {downloadHref && (
                              <a
                                href={downloadHref}
                                className="btn btn-sm"
                                target="_blank"
                                rel="noopener noreferrer"
                                aria-label={`Download ${rv.file_name || rv.name}`}
                                title="Download file"
                                style={{ minWidth: 28, minHeight: 28, padding: '0 8px' }}
                              >
                                <Download size={13} />
                              </a>
                            )}
                            {!rv.is_default && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                aria-label={`Set ${rv.name} as default resume`}
                                onClick={async () => {
                                  try {
                                    await api.updateResume(rv.id, { is_default: true });
                                    notify(`Set ${rv.name} as default.`);
                                    onRefresh();
                                  } catch (err) {
                                    notify(err instanceof Error ? err.message : 'Failed to set default resume', true);
                                  }
                                }}
                                title="Make default"
                                style={{ minWidth: 28, minHeight: 28, padding: '0 8px' }}
                              >
                                <Star size={13} />
                              </button>
                            )}
                            <InlineConfirm
                              label={<Trash2 size={14} />}
                              confirmLabel="Delete"
                              cancelLabel="Cancel"
                              variant="ghost"
                              size="sm"
                              ariaLabel={`Delete resume variant ${rv.name}`}
                              title={`Delete ${rv.name}`}
                              onConfirm={() => handleDeleteResume(rv)}
                            />
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === 'answers' && (
        <div
          id={`${idPrefix}-panel-answers`}
          role="tabpanel"
          aria-labelledby={`${idPrefix}-tab-answers`}
          style={{ display: 'flex', flexDirection: 'column', gap: 16 }}
        >
          <form onSubmit={handleCreateAnswer} className="card">
            <h3 className="card-title">Add Reusable Screening Answer</h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-ans-q`}>Question Prompt *</label>
                <input id={`${idPrefix}-ans-q`} value={ansQ} onChange={(e) => setAnsQ(e.target.value)} placeholder="Describe a complex system you built" required />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-ans-kw`}>Match Keywords</label>
                <input id={`${idPrefix}-ans-kw`} value={ansKw} onChange={(e) => setAnsKw(e.target.value)} placeholder="complex,architecture,scale,project" />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-ans-cat`}>Category</label>
                <select id={`${idPrefix}-ans-cat`} value={ansCategory} onChange={(e) => setAnsCategory(e.target.value)}>
                  <option value="general">General</option>
                  <option value="motivation">Motivation</option>
                  <option value="logistics">Logistics</option>
                  <option value="compensation">Compensation</option>
                  <option value="experience">Experience</option>
                </select>
              </div>
            </div>
            <div className="field" style={{ marginTop: 10 }}>
              <label htmlFor={`${idPrefix}-ans-text`}>Answer</label>
              <textarea id={`${idPrefix}-ans-text`} rows={3} value={ansText} onChange={(e) => setAnsText(e.target.value)} placeholder="Write your verified reusable answer..." />
            </div>
            <button type="submit" className="btn btn-primary btn-sm" style={{ marginTop: 10 }}>
              <Plus size={14} /> Save Answer
            </button>
          </form>

          {answers.map((item) => (
            <AnswerCard
              key={item.id}
              item={item}
              onSave={(val) => handleInlineAnswerSave(item, val)}
              onDelete={() => handleDeleteAnswer(item)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function AnswerCard({
  item,
  onSave,
  onDelete,
}: {
  item: AnswerBankItem;
  onSave: (val: string) => void;
  onDelete: () => Promise<void> | void;
}) {
  const fieldId = useId();
  const [val, setVal] = useState(item.answer);
  useEffect(() => setVal(item.answer), [item.answer]);

  return (
    <div className="card">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10, marginBottom: 8 }}>
        <div>
          <label htmlFor={fieldId} style={{ fontWeight: 600, display: 'block', cursor: 'pointer' }}>
            {item.question}
          </label>
          <div className="muted">
            Category: {item.category} {item.keywords_csv ? `· Keywords: ${item.keywords_csv}` : ''}
          </div>
        </div>
        <InlineConfirm
          label={<Trash2 size={14} />}
          confirmLabel="Delete"
          cancelLabel="Cancel"
          variant="ghost"
          size="sm"
          ariaLabel={`Delete answer for ${item.question}`}
          title="Delete answer"
          onConfirm={onDelete}
        />
      </div>
      <div className="field">
        <textarea
          id={fieldId}
          rows={3}
          value={val}
          aria-label={`Answer text for ${item.question}`}
          onChange={(e) => setVal(e.target.value)}
          placeholder="Fill in your reusable answer..."
        />
      </div>
      <button
        type="button"
        className="btn btn-sm"
        style={{ marginTop: 8, minHeight: 28 }}
        disabled={val === item.answer}
        onClick={() => onSave(val)}
      >
        Save Changes
      </button>
    </div>
  );
}
