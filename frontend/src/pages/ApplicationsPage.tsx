import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Clock,
  ExternalLink,
  Kanban,
  List,
  Plus,
  UserPlus,
  Users,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { Contact, Job, JobStatus } from '../types';
import { KanbanBoard } from '../components/KanbanBoard';
import { AtsBadge, ScorePill, formatShortDate } from '../components/StatusBadge';
import { ContactsPage } from './ContactsPage';

export type ApplicationsTab = 'list' | 'board' | 'contacts';

interface Props {
  jobs: Job[];
  contacts: Contact[];
  tab: ApplicationsTab;
  onTabChange: (t: ApplicationsTab) => void;
  onOpenJob: (id: number, queueIds?: number[]) => void;
  onRequestMarkApplied: (job: Job) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

const ACTIVE_STATUSES: JobStatus[] = [
  'shortlisted',
  'tailored',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
];

const ACTIVE_STATUS_SET: ReadonlySet<JobStatus> = new Set(ACTIVE_STATUSES);
const CLOSED_STATUS_SET: ReadonlySet<JobStatus> = new Set(['rejected', 'withdrawn', 'ghosted']);
const PRE_APPLIED_SET: ReadonlySet<JobStatus> = new Set(['discovered', 'shortlisted', 'tailored']);

const STAGE_PRIORITY: Record<JobStatus, number> = {
  offer: 0,
  interview: 1,
  screening: 2,
  assessment: 3,
  applied: 4,
  tailored: 5,
  shortlisted: 6,
  discovered: 99,
  rejected: 99,
  withdrawn: 99,
  ghosted: 99,
  skipped: 99,
};

const STAGE_LABEL: Record<string, string> = {
  shortlisted: 'Shortlisted',
  tailored: 'Tailored',
  applied: 'Applied',
  assessment: 'Assessment',
  screening: 'Screening',
  interview: 'Interview',
  offer: 'Offer',
  rejected: 'Rejected',
  withdrawn: 'Withdrawn',
  ghosted: 'Ghosted',
};

const STAGE_TONE: Record<string, { bg: string; color: string }> = {
  shortlisted: { bg: 'var(--warning-soft)', color: 'var(--warning)' },
  tailored: { bg: 'var(--primary-soft)', color: 'var(--primary-soft-text)' },
  applied: { bg: 'var(--info-soft)', color: 'var(--info)' },
  assessment: { bg: 'var(--info-soft)', color: 'var(--info)' },
  screening: { bg: 'var(--primary-soft)', color: 'var(--primary-soft-text)' },
  interview: { bg: 'var(--success-soft)', color: 'var(--success)' },
  offer: { bg: 'var(--success-soft)', color: 'var(--success)' },
  rejected: { bg: 'var(--danger-soft)', color: 'var(--danger)' },
  withdrawn: { bg: 'var(--surface-alt)', color: 'var(--text-muted)' },
  ghosted: { bg: 'var(--surface-alt)', color: 'var(--text-muted)' },
};

function normCompany(name: string | undefined | null): string {
  return (name || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function localTodayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function followUpInfo(iso: string | null | undefined): { overdue: boolean; label: string; dateStr: string } | null {
  if (!iso) return null;
  const dateStr = iso.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr)) return null;
  const today = localTodayIso();
  if (dateStr < today) return { overdue: true, label: `Overdue`, dateStr };
  return { overdue: false, label: `Due ${dateStr}`, dateStr };
}

function buildReferralSearchUrl(companyName: string): string {
  const cleanCo = (companyName || '').trim().replace(/"/g, '');
  const query = `"${cleanCo}" Bengaluru ("Software Engineer" OR "Engineering Manager")`;
  return `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(query)}&origin=SWITCH_SEARCH_VERTICAL`;
}

function parseTimestamp(iso: string | null | undefined): number {
  if (!iso) return 0;
  const ts = new Date(iso).getTime();
  return Number.isNaN(ts) ? 0 : ts;
}

export function ApplicationsPage({
  jobs,
  contacts,
  tab,
  onTabChange,
  onOpenJob,
  onRequestMarkApplied,
  onRefresh,
  notify,
}: Props) {
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const [openReferrerJobId, setOpenReferrerJobId] = useState<number | null>(null);
  const [showAddReferrerForm, setShowAddReferrerForm] = useState(false);
  const [refName, setRefName] = useState('');
  const [refRole, setRefRole] = useState('');
  const [refLinkedin, setRefLinkedin] = useState('');
  const [refType, setRefType] = useState('referral');
  const [refSaving, setRefSaving] = useState(false);
  const [closedOpen, setClosedOpen] = useState(false);
  const activePopoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (openReferrerJobId === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpenReferrerJobId(null);
        setShowAddReferrerForm(false);
      }
    };
    const onMouseDown = (e: MouseEvent) => {
      if (activePopoverRef.current && !activePopoverRef.current.contains(e.target as Node)) {
        setOpenReferrerJobId(null);
        setShowAddReferrerForm(false);
      }
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onMouseDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onMouseDown);
    };
  }, [openReferrerJobId]);

  const activeJobs = useMemo(() => {
    return jobs
      .filter((j) => ACTIVE_STATUS_SET.has(j.status))
      .sort((a, b) => {
        const pDiff = (STAGE_PRIORITY[a.status] ?? 99) - (STAGE_PRIORITY[b.status] ?? 99);
        if (pDiff !== 0) return pDiff;
        const tA = parseTimestamp(a.updated_at || a.discovered_at);
        const tB = parseTimestamp(b.updated_at || b.discovered_at);
        return tB - tA;
      });
  }, [jobs]);

  const closedJobs = useMemo(() => {
    return jobs
      .filter((j) => CLOSED_STATUS_SET.has(j.status))
      .sort((a, b) => parseTimestamp(b.updated_at || b.discovered_at) - parseTimestamp(a.updated_at || a.discovered_at));
  }, [jobs]);

  const activeQueueIds = useMemo(() => activeJobs.map((j) => j.id), [activeJobs]);

  const contactsByCompany = useMemo(() => {
    const map = new Map<string, Contact[]>();
    for (const c of contacts) {
      const key = normCompany(c.company_name);
      if (!key) continue;
      const list = map.get(key) || [];
      list.push(c);
      map.set(key, list);
    }
    return map;
  }, [contacts]);

  const contactsByJobId = useMemo(() => {
    const map = new Map<number, Contact[]>();
    for (const c of contacts) {
      if (c.job_id == null) continue;
      const list = map.get(c.job_id) || [];
      list.push(c);
      map.set(c.job_id, list);
    }
    return map;
  }, [contacts]);

  const getMatchedContacts = (job: Job): Contact[] => {
    const byCo = contactsByCompany.get(normCompany(job.company_name)) || [];
    const byJob = contactsByJobId.get(job.id) || [];
    if (byJob.length === 0) return byCo;
    if (byCo.length === 0) return byJob;
    const seen = new Set<number>();
    const out: Contact[] = [];
    for (const c of [...byJob, ...byCo]) {
      if (seen.has(c.id)) continue;
      seen.add(c.id);
      out.push(c);
    }
    return out;
  };

  const counts = useMemo(() => {
    let applied = 0;
    let interviewsOffers = 0;
    for (const j of activeJobs) {
      if (j.status === 'applied' || j.status === 'assessment' || j.status === 'screening') applied += 1;
      if (j.status === 'interview' || j.status === 'offer') interviewsOffers += 1;
    }
    return {
      active: activeJobs.length,
      applied,
      interviewsOffers,
      contacts: contacts.length,
    };
  }, [activeJobs, contacts.length]);

  const handleStatusUpdate = async (job: Job, nextStatus: JobStatus) => {
    if (job.status === nextStatus) return;
    setBusyJobId(job.id);
    try {
      await api.updateJob(job.id, { status: nextStatus });
      notify(`${job.company_name} — ${job.title}: moved to ${STAGE_LABEL[nextStatus] || nextStatus}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update status', true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleMoveStatus = (jobId: number, status: JobStatus) => {
    const target = jobs.find((j) => j.id === jobId);
    if (!target || target.status === status) return;
    if (status === 'applied' && PRE_APPLIED_SET.has(target.status)) {
      onRequestMarkApplied(target);
      return;
    }
    void handleStatusUpdate(target, status);
  };

  const toggleReferrerPopover = (jobId: number) => {
    setOpenReferrerJobId((curr) => {
      if (curr === jobId) {
        setShowAddReferrerForm(false);
        return null;
      }
      setShowAddReferrerForm(false);
      setRefName('');
      setRefRole('');
      setRefLinkedin('');
      setRefType('referral');
      return jobId;
    });
  };

  const handleQuickAddReferrer = async (e: React.FormEvent, job: Job) => {
    e.preventDefault();
    if (!refName.trim()) return;
    setRefSaving(true);
    try {
      await api.createContact({
        company_id: job.company_id ?? undefined,
        company_name: job.company_name,
        job_id: job.id,
        name: refName.trim(),
        role: refRole.trim(),
        linkedin_url: refLinkedin.trim(),
        relationship_type: refType,
      });
      setRefName('');
      setRefRole('');
      setRefLinkedin('');
      setShowAddReferrerForm(false);
      notify(`Saved referrer ${refName.trim()} for ${job.company_name}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save referrer', true);
    } finally {
      setRefSaving(false);
    }
  };

  const renderClosedSection = () => (
    <details
      open={closedOpen}
      onToggle={(e) => setClosedOpen((e.currentTarget as HTMLDetailsElement).open)}
      style={{
        marginTop: 18,
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius)',
        background: 'var(--surface)',
      }}
    >
      <summary
        style={{
          cursor: 'pointer',
          padding: '12px 16px',
          fontSize: 13,
          fontWeight: 600,
          color: 'var(--text-muted)',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          listStyle: 'none',
          userSelect: 'none',
        }}
      >
        {closedOpen ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        <span>Closed / Rejected ({closedJobs.length})</span>
      </summary>
      <div style={{ borderTop: '1px solid var(--border)', padding: closedJobs.length ? '8px 16px 12px' : '16px' }}>
        {closedJobs.length === 0 ? (
          <div className="muted" style={{ fontSize: 13 }}>No rejected, withdrawn, or ghosted applications.</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {closedJobs.map((job) => {
              const tone = STAGE_TONE[job.status] || STAGE_TONE.rejected;
              return (
                <div
                  key={job.id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                    flexWrap: 'wrap',
                    padding: '8px 10px',
                    border: '1px solid var(--border)',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--bg)',
                  }}
                >
                  <button
                    type="button"
                    onClick={() => onOpenJob(job.id, closedJobs.map((j) => j.id))}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      padding: 0,
                      textAlign: 'left',
                      cursor: 'pointer',
                      minWidth: 0,
                      flex: '1 1 240px',
                    }}
                  >
                    <div style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--text)' }}>{job.title}</div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {job.company_name} · Updated {formatShortDate(job.updated_at)}
                    </div>
                  </button>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                    <span
                      className="rd-apps-stage-pill badge"
                      data-stage={job.status}
                      style={{ background: tone.bg, color: tone.color, textTransform: 'capitalize' }}
                    >
                      {STAGE_LABEL[job.status] || job.status}
                    </span>
                    <select
                      aria-label={`Restore ${job.title} status`}
                      value=""
                      disabled={busyJobId === job.id}
                      onChange={(e) => {
                        const next = e.target.value as JobStatus;
                        if (next) void handleStatusUpdate(job, next);
                      }}
                      style={{ height: 30, fontSize: 12, minWidth: 118 }}
                    >
                      <option value="">Restore to…</option>
                      {ACTIVE_STATUSES.map((s) => (
                        <option key={s} value={s}>{STAGE_LABEL[s] || s}</option>
                      ))}
                    </select>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </details>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <header className="rd-apps-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 18, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
            <strong className="tabular" style={{ fontSize: 20 }}>{counts.active}</strong>
            <span className="muted" style={{ fontSize: 13 }}>Active roles</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
            <strong className="tabular" style={{ fontSize: 16 }}>{counts.applied}</strong>
            <span className="muted" style={{ fontSize: 12.5 }}>Applied</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
            <strong className="tabular" style={{ fontSize: 16, color: counts.interviewsOffers > 0 ? 'var(--success)' : undefined }}>
              {counts.interviewsOffers}
            </strong>
            <span className="muted" style={{ fontSize: 12.5 }}>Interviews / Offers</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
            <strong className="tabular" style={{ fontSize: 16 }}>{counts.contacts}</strong>
            <span className="muted" style={{ fontSize: 12.5 }}>Contacts</span>
          </div>
        </div>

        <div className="rd-apps-tabs" role="tablist" aria-label="Applications view">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'list'}
            className={`tab-btn ${tab === 'list' ? 'active' : ''}`}
            onClick={() => onTabChange('list')}
          >
            <List size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
            List
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'board'}
            className={`tab-btn ${tab === 'board' ? 'active' : ''}`}
            onClick={() => onTabChange('board')}
          >
            <Kanban size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
            Board
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'contacts'}
            className={`tab-btn ${tab === 'contacts' ? 'active' : ''}`}
            onClick={() => onTabChange('contacts')}
          >
            <Users size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
            Contacts ({contacts.length})
          </button>
        </div>
      </header>

      {tab === 'list' && (
        <div>
          {activeJobs.length === 0 ? (
            <div className="rd-empty">
              Shortlist or apply to roles in Pipeline to track them here.
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {activeJobs.map((job) => {
                const matchedContacts = getMatchedContacts(job);
                const followUp = followUpInfo(job.follow_up_at);
                const tone = STAGE_TONE[job.status] || STAGE_TONE.applied;
                const chance = job.match_details?.acceptance_score ?? job.match_score;
                const isPopoverOpen = openReferrerJobId === job.id;
                const referralUrl = job.enrichment?.referral_search_url || buildReferralSearchUrl(job.company_name);
                const isBusy = busyJobId === job.id;

                return (
                  <div
                    key={job.id}
                    ref={isPopoverOpen ? activePopoverRef : undefined}
                    className="rd-apps-row"
                    style={{ position: 'relative' }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 12,
                        flexWrap: 'wrap',
                        width: '100%',
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => onOpenJob(job.id, activeQueueIds)}
                        style={{
                          background: 'transparent',
                          border: 'none',
                          padding: 0,
                          textAlign: 'left',
                          cursor: 'pointer',
                          flex: '1 1 260px',
                          minWidth: 0,
                        }}
                      >
                        <div style={{ fontWeight: 600, fontSize: 14, color: 'var(--text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {job.title}
                        </div>
                        <div
                          className="muted"
                          style={{
                            fontSize: 12.5,
                            display: 'flex',
                            alignItems: 'center',
                            gap: 8,
                            flexWrap: 'wrap',
                            marginTop: 2,
                          }}
                        >
                          <strong style={{ color: 'var(--text-muted)', fontWeight: 500 }}>{job.company_name}</strong>
                          {job.location && <span>· {job.location}</span>}
                          <AtsBadge ats={job.ats_type} />
                          <ScorePill score={chance} blocked={job.match_details?.blocked} />
                        </div>
                      </button>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', flexShrink: 0 }}>
                        <span
                          className="rd-apps-stage-pill badge"
                          data-stage={job.status}
                          style={{ background: tone.bg, color: tone.color }}
                        >
                          {STAGE_LABEL[job.status] || job.status}
                        </span>

                        {followUp && (
                          <span
                            className="badge"
                            title={`Follow-up date: ${followUp.dateStr}`}
                            style={{
                              background: followUp.overdue ? 'var(--danger-soft)' : 'var(--warning-soft)',
                              color: followUp.overdue ? 'var(--danger)' : 'var(--warning)',
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: 4,
                            }}
                          >
                            <Clock size={11} />
                            {followUp.overdue ? `Overdue (${followUp.dateStr})` : followUp.label}
                          </span>
                        )}

                        <button
                          type="button"
                          className="btn btn-sm"
                          aria-expanded={isPopoverOpen}
                          onClick={() => toggleReferrerPopover(job.id)}
                          style={{
                            background: matchedContacts.length > 0 ? 'var(--success-soft)' : 'var(--surface-alt)',
                            color: matchedContacts.length > 0 ? 'var(--success)' : 'var(--text-muted)',
                            borderColor: matchedContacts.length > 0 ? 'transparent' : 'var(--border)',
                            fontSize: 12,
                          }}
                        >
                          <Users size={12} />
                          Referrers{matchedContacts.length > 0 ? ` (${matchedContacts.length})` : ''}
                        </button>

                        {(job.status === 'shortlisted' || job.status === 'tailored') && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            disabled={isBusy}
                            onClick={() => onRequestMarkApplied(job)}
                          >
                            Mark Applied
                          </button>
                        )}

                        {(job.status === 'applied' || job.status === 'assessment' || job.status === 'screening') && (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'interview')}
                              style={{ color: 'var(--success)' }}
                            >
                              Interview
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'rejected')}
                              style={{ color: 'var(--danger)' }}
                            >
                              Rejected
                            </button>
                          </>
                        )}

                        {job.status === 'interview' && (
                          <>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'offer')}
                            >
                              Offer
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'rejected')}
                              style={{ color: 'var(--danger)' }}
                            >
                              Rejected
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    {isPopoverOpen && (
                      <div
                        style={{
                          marginTop: 10,
                          padding: 12,
                          border: '1px solid var(--border)',
                          borderRadius: 'var(--radius-sm)',
                          background: 'var(--surface-alt)',
                          width: '100%',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 10,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                          <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                            Referrers &amp; Contacts at {job.company_name} ({matchedContacts.length})
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <a
                              href={referralUrl}
                              target="_blank"
                              rel="noreferrer"
                              className="btn btn-sm"
                              style={{ fontSize: 12 }}
                            >
                              <ExternalLink size={12} /> Find on LinkedIn
                            </a>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setShowAddReferrerForm((v) => !v)}
                              style={{ fontSize: 12 }}
                            >
                              {showAddReferrerForm ? <X size={12} /> : <UserPlus size={12} />}
                              {showAddReferrerForm ? 'Cancel' : '+ Add Referrer'}
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              aria-label="Close referrers panel"
                              onClick={() => {
                                setOpenReferrerJobId(null);
                                setShowAddReferrerForm(false);
                              }}
                              style={{ padding: '4px 6px' }}
                            >
                              <X size={13} />
                            </button>
                          </div>
                        </div>

                        {matchedContacts.length === 0 ? (
                          <div className="muted" style={{ fontSize: 12.5 }}>
                            No contacts saved for {job.company_name} yet. Use LinkedIn search or add a referrer below.
                          </div>
                        ) : (
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                            {matchedContacts.map((c) => (
                              <div
                                key={c.id}
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  justifyContent: 'space-between',
                                  gap: 8,
                                  padding: '6px 10px',
                                  borderRadius: 'var(--radius-sm)',
                                  border: '1px solid var(--border)',
                                  background: 'var(--surface)',
                                  fontSize: 12.5,
                                }}
                              >
                                <div style={{ minWidth: 0 }}>
                                  <strong>{c.name}</strong>
                                  {c.role && <span className="muted"> · {c.role}</span>}
                                  <span className="muted" style={{ textTransform: 'capitalize' }}>
                                    {' '}· {c.relationship_type.replace('_', ' ')}
                                  </span>
                                  {c.email && <span className="muted"> · {c.email}</span>}
                                </div>
                                {c.linkedin_url && (
                                  <a
                                    href={c.linkedin_url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="btn btn-ghost btn-sm"
                                    style={{ padding: '2px 6px' }}
                                    title={`Open ${c.name} on LinkedIn`}
                                  >
                                    <ExternalLink size={12} />
                                  </a>
                                )}
                              </div>
                            ))}
                          </div>
                        )}

                        {showAddReferrerForm && (
                          <form
                            onSubmit={(e) => void handleQuickAddReferrer(e, job)}
                            style={{
                              display: 'flex',
                              gap: 8,
                              flexWrap: 'wrap',
                              alignItems: 'flex-end',
                              paddingTop: 8,
                              borderTop: '1px solid var(--border)',
                            }}
                          >
                            <div className="field" style={{ flex: '1 1 150px' }}>
                              <label>Name *</label>
                              <input
                                value={refName}
                                onChange={(e) => setRefName(e.target.value)}
                                placeholder="Full name"
                                required
                              />
                            </div>
                            <div className="field" style={{ flex: '1 1 150px' }}>
                              <label>Role</label>
                              <input
                                value={refRole}
                                onChange={(e) => setRefRole(e.target.value)}
                                placeholder="Senior Engineer"
                              />
                            </div>
                            <div className="field" style={{ flex: '0 1 140px' }}>
                              <label>Type</label>
                              <select value={refType} onChange={(e) => setRefType(e.target.value)}>
                                <option value="referral">Referral</option>
                                <option value="hiring_manager">Hiring Manager</option>
                                <option value="recruiter">Recruiter</option>
                                <option value="peer">Peer</option>
                              </select>
                            </div>
                            <div className="field" style={{ flex: '1 1 200px' }}>
                              <label>LinkedIn URL</label>
                              <input
                                value={refLinkedin}
                                onChange={(e) => setRefLinkedin(e.target.value)}
                                placeholder="https://linkedin.com/in/..."
                              />
                            </div>
                            <button type="submit" className="btn btn-primary btn-sm" disabled={refSaving || !refName.trim()}>
                              <Plus size={13} /> {refSaving ? 'Saving...' : 'Save'}
                            </button>
                          </form>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {renderClosedSection()}
        </div>
      )}

      {tab === 'board' && (
        <div>
          {activeJobs.length === 0 ? (
            <div className="rd-empty">
              Shortlist or apply to roles in Pipeline to track them here.
            </div>
          ) : (
            <KanbanBoard
              jobs={activeJobs}
              statuses={ACTIVE_STATUSES}
              compact={true}
              onOpenJob={(id) => onOpenJob(id, activeQueueIds)}
              onMoveStatus={handleMoveStatus}
              onRequestMarkApplied={onRequestMarkApplied}
            />
          )}

          {renderClosedSection()}
        </div>
      )}

      {tab === 'contacts' && (
        <ContactsPage
          contacts={contacts}
          embedded
          onRefresh={onRefresh}
          notify={notify}
        />
      )}
    </div>
  );
}
