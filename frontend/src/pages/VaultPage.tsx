import React, { useEffect, useRef, useState } from 'react';
import { Download, Plus, Star, Trash2, Upload } from 'lucide-react';
import { api } from '../api';
import type { AnswerBankItem, Profile, ResumeVariant } from '../types';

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

  // Resume form
  const [rvName, setRvName] = useState('');
  const [rvFocus, setRvFocus] = useState('');
  const [rvNotes, setRvNotes] = useState('');
  const [rvDefault, setRvDefault] = useState(false);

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

  return (
    <div className={embedded ? 'rd-embedded' : undefined} style={embedded ? { display: 'flex', flexDirection: 'column', gap: 14 } : undefined}>
      <div className="tabs" style={embedded ? { marginBottom: 0 } : undefined}>
        <button className={`tab-btn ${subTab === 'profile' ? 'active' : ''}`} onClick={() => setSubTab('profile')}>
          Candidate Profile &amp; Preferences
        </button>
        <button className={`tab-btn ${subTab === 'resumes' ? 'active' : ''}`} onClick={() => setSubTab('resumes')}>
          Resume Vault ({resumes.length})
        </button>
        <button className={`tab-btn ${subTab === 'answers' ? 'active' : ''}`} onClick={() => setSubTab('answers')}>
          Answer Bank ({answers.length})
        </button>
      </div>

      {subTab === 'profile' && form && (
        <form onSubmit={handleSaveProfile} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="card">
            <h3 className="card-title">Identity &amp; Links (used by Extension Autofill)</h3>
            <div className="field-grid">
              <div className="field">
                <label>Full Name</label>
                <input value={form.full_name} onChange={(e) => updateForm({ full_name: e.target.value })} />
              </div>
              <div className="field">
                <label>Email</label>
                <input type="email" value={form.email} onChange={(e) => updateForm({ email: e.target.value })} />
              </div>
              <div className="field">
                <label>Phone</label>
                <input value={form.phone} onChange={(e) => updateForm({ phone: e.target.value })} />
              </div>
              <div className="field">
                <label>Current Location</label>
                <input value={form.location} onChange={(e) => updateForm({ location: e.target.value })} placeholder="Bengaluru, India" />
              </div>
              <div className="field">
                <label>LinkedIn URL</label>
                <input value={form.linkedin_url} onChange={(e) => updateForm({ linkedin_url: e.target.value })} />
              </div>
              <div className="field">
                <label>GitHub URL</label>
                <input value={form.github_url} onChange={(e) => updateForm({ github_url: e.target.value })} />
              </div>
              <div className="field">
                <label>Portfolio / Website</label>
                <input value={form.portfolio_url} onChange={(e) => updateForm({ portfolio_url: e.target.value })} />
              </div>
              <div className="field">
                <label>Current Company</label>
                <input value={form.current_company} onChange={(e) => updateForm({ current_company: e.target.value })} />
              </div>
              <div className="field">
                <label>Current Title</label>
                <input value={form.current_title} onChange={(e) => updateForm({ current_title: e.target.value })} />
              </div>
              <div className="field">
                <label>Work Authorization</label>
                <input value={form.work_authorization} onChange={(e) => updateForm({ work_authorization: e.target.value })} placeholder="Authorized to work in India" />
              </div>
            </div>
            <div className="field" style={{ marginTop: 12 }}>
              <label>Headline</label>
              <input value={form.headline} onChange={(e) => updateForm({ headline: e.target.value })} placeholder="Backend & Full-Stack Engineer" />
            </div>
            <div className="field" style={{ marginTop: 12 }}>
              <label>Short Summary / Elevator Pitch</label>
              <textarea rows={3} value={form.summary} onChange={(e) => updateForm({ summary: e.target.value })} />
            </div>
            <div style={{ display: 'flex', gap: 18, marginTop: 12, flexWrap: 'wrap' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={form.requires_sponsorship} onChange={(e) => updateForm({ requires_sponsorship: e.target.checked })} />
                Requires visa sponsorship
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input type="checkbox" checked={form.willing_to_relocate} onChange={(e) => updateForm({ willing_to_relocate: e.target.checked })} />
                Willing to relocate
              </label>
            </div>
          </div>

          <div className="card">
            <h3 className="card-title">Scoring &amp; Matching Preferences</h3>
            <div className="field-grid">
              <div className="field">
                <label>Years of Experience</label>
                <input
                  type="number"
                  step="0.5"
                  value={form.years_experience ?? ''}
                  onChange={(e) => updateForm({ years_experience: e.target.value === '' ? null : Number(e.target.value) })}
                />
              </div>
              <div className="field">
                <label>Notice Period</label>
                <input value={form.notice_period} onChange={(e) => updateForm({ notice_period: e.target.value })} placeholder="30 days / Immediate" />
              </div>
              <div className="field">
                <label>Target Roles (comma separated)</label>
                <input value={rolesText} onChange={(e) => { markDirty(); setRolesText(e.target.value); }} placeholder="Backend Engineer, Software Engineer, Full Stack Engineer" />
              </div>
              <div className="field">
                <label>Core Skills (comma separated)</label>
                <input value={skillsText} onChange={(e) => { markDirty(); setSkillsText(e.target.value); }} placeholder="Python, TypeScript, React, FastAPI, PostgreSQL" />
              </div>
              <div className="field">
                <label>Preferred Locations (comma separated)</label>
                <input value={locsText} onChange={(e) => { markDirty(); setLocsText(e.target.value); }} placeholder="Bengaluru, Remote, Hyderabad" />
              </div>
              <div className="field">
                <label>Blocked Companies</label>
                <div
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
                  <a href="#/config" style={{ fontWeight: 500 }}>
                    Manage in Configuration &rarr;
                  </a>
                </div>
              </div>
              <div className="field">
                <label>Minimum Expected Compensation</label>
                <input
                  type="number"
                  value={form.salary_min ?? ''}
                  onChange={(e) => updateForm({ salary_min: e.target.value === '' ? null : Number(e.target.value) })}
                />
              </div>
              <div className="field">
                <label>Currency</label>
                <input value={form.salary_currency} onChange={(e) => updateForm({ salary_currency: e.target.value })} placeholder="INR / USD" />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 14, marginTop: 12, alignItems: 'center' }}>
              <span className="muted" style={{ fontWeight: 600 }}>Preferred Work Modes:</span>
              {['remote', 'hybrid', 'onsite'].map((m) => (
                <label key={m} style={{ display: 'flex', alignItems: 'center', gap: 5, textTransform: 'capitalize', cursor: 'pointer' }}>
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
                <label>Gender</label>
                <input value={form.gender} onChange={(e) => updateForm({ gender: e.target.value })} placeholder="Prefer not to say" />
              </div>
              <div className="field">
                <label>Ethnicity</label>
                <input value={form.ethnicity} onChange={(e) => updateForm({ ethnicity: e.target.value })} placeholder="Optional" />
              </div>
              <div className="field">
                <label>Veteran Status</label>
                <input value={form.veteran_status} onChange={(e) => updateForm({ veteran_status: e.target.value })} placeholder="Optional" />
              </div>
              <div className="field">
                <label>Disability Status</label>
                <input value={form.disability_status} onChange={(e) => updateForm({ disability_status: e.target.value })} placeholder="Optional" />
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
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <form onSubmit={handleCreateResume} className="card">
            <h3 className="card-title">Create Resume Variant</h3>
            <div className="field-grid">
              <div className="field">
                <label>Variant Name *</label>
                <input value={rvName} onChange={(e) => setRvName(e.target.value)} placeholder="Backend Python v2" required />
              </div>
              <div className="field">
                <label>Role Focus</label>
                <input value={rvFocus} onChange={(e) => setRvFocus(e.target.value)} placeholder="Backend / Distributed Systems" />
              </div>
              <div className="field">
                <label>Notes</label>
                <input value={rvNotes} onChange={(e) => setRvNotes(e.target.value)} placeholder="Highlights API scaling metrics" />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 14, alignItems: 'center', marginTop: 12 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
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
                  <th>Name</th>
                  <th>Role Focus</th>
                  <th>File</th>
                  <th style={{ width: 280 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {resumes.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="empty-state">No resume variants yet.</td>
                  </tr>
                ) : (
                  resumes.map((rv) => (
                    <tr key={rv.id}>
                      <td>
                        <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 6 }}>
                          {rv.name}
                          {rv.is_default && <span className="badge" style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)' }}>Default</span>}
                        </div>
                        {rv.notes && <div className="muted">{rv.notes}</div>}
                      </td>
                      <td>{rv.role_focus || '—'}</td>
                      <td className="muted">
                        {rv.has_file && rv.file_name
                          ? `${rv.file_name} (${Math.max(1, Math.round((rv.file_size || 0) / 1024))} KB)`
                          : 'No file uploaded'}
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          <label className="btn btn-sm" style={{ cursor: 'pointer' }}>
                            <Upload size={13} /> Upload
                            <input
                              type="file"
                              accept=".pdf,.doc,.docx,.txt,.md"
                              style={{ display: 'none' }}
                              onChange={(e) => handleUploadFile(rv.id, e.target.files?.[0])}
                            />
                          </label>
                          {rv.has_file && (
                            <a href={`/api/resumes/${rv.id}/download`} className="btn btn-sm" target="_blank" rel="noreferrer">
                              <Download size={13} />
                            </a>
                          )}
                          {!rv.is_default && (
                            <button
                              className="btn btn-sm"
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
                            >
                              <Star size={13} />
                            </button>
                          )}
                          <button
                            className="btn btn-ghost btn-sm"
                            style={{ color: 'var(--danger)' }}
                            onClick={async () => {
                              if (!window.confirm(`Delete resume variant "${rv.name}"?`)) return;
                              try {
                                await api.deleteResume(rv.id);
                                notify('Deleted.');
                                onRefresh();
                              } catch (err) {
                                notify(err instanceof Error ? err.message : 'Failed to delete resume', true);
                              }
                            }}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === 'answers' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <form onSubmit={handleCreateAnswer} className="card">
            <h3 className="card-title">Add Reusable Screening Answer</h3>
            <div className="field-grid">
              <div className="field">
                <label>Question Prompt *</label>
                <input value={ansQ} onChange={(e) => setAnsQ(e.target.value)} placeholder="Describe a complex system you built" required />
              </div>
              <div className="field">
                <label>Match Keywords (for extension autofill)</label>
                <input value={ansKw} onChange={(e) => setAnsKw(e.target.value)} placeholder="complex,architecture,scale,project" />
              </div>
              <div className="field">
                <label>Category</label>
                <select value={ansCategory} onChange={(e) => setAnsCategory(e.target.value)}>
                  <option value="general">General</option>
                  <option value="motivation">Motivation</option>
                  <option value="logistics">Logistics</option>
                  <option value="compensation">Compensation</option>
                  <option value="experience">Experience</option>
                </select>
              </div>
            </div>
            <div className="field" style={{ marginTop: 10 }}>
              <label>Answer</label>
              <textarea rows={3} value={ansText} onChange={(e) => setAnsText(e.target.value)} placeholder="Write your verified reusable answer..." />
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
              onDelete={async () => {
                if (!window.confirm(`Delete answer "${item.question}"?`)) return;
                try {
                  await api.deleteAnswer(item.id);
                  notify('Answer removed.');
                  onRefresh();
                } catch (err) {
                  notify(err instanceof Error ? err.message : 'Failed to delete answer', true);
                }
              }}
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
  onDelete: () => void;
}) {
  const [val, setVal] = useState(item.answer);
  useEffect(() => setVal(item.answer), [item.answer]);

  return (
    <div className="card">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 10, marginBottom: 8 }}>
        <div>
          <div style={{ fontWeight: 600 }}>{item.question}</div>
          <div className="muted">
            Category: {item.category} {item.keywords_csv ? `· Keywords: ${item.keywords_csv}` : ''}
          </div>
        </div>
        <button className="btn btn-ghost btn-sm" style={{ color: 'var(--danger)' }} onClick={onDelete}>
          <Trash2 size={14} />
        </button>
      </div>
      <div className="field">
        <textarea rows={3} value={val} onChange={(e) => setVal(e.target.value)} placeholder="Fill in your reusable answer..." />
      </div>
      <button
        className="btn btn-sm"
        style={{ marginTop: 8 }}
        disabled={val === item.answer}
        onClick={() => onSave(val)}
      >
        Save Changes
      </button>
    </div>
  );
}
