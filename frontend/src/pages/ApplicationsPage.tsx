import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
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
import { AtsBadge, ScorePill } from '../components/StatusBadge';
import { TabBar, getTabId, getTabPanelId } from '../components/Tabs';
import { ContactsPage } from './ContactsPage';
import { formatShortDate } from '../utils/dates';
import { PIPELINE_STATUSES, REJECTED_CLOSED_STATUSES } from '../utils/jobFilters';
import { getStatusMeta } from '../utils/jobMeta';
import { buildReferralSearchUrl, safeHttpUrl, safeMailtoHref } from '../utils/urls';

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

const RESTORE_STATUSES: JobStatus[] = ['discovered', ...ACTIVE_STATUSES];
const MORE_STAGE_ORDER: JobStatus[] = [...ACTIVE_STATUSES, 'ghosted', 'withdrawn', 'rejected', 'skipped'];

const ACCORDION_STORAGE_KEY = 'job_applier_apps_sections_v1';

interface AccordionState {
  closed: boolean;
  skipped: boolean;
  listingClosed: boolean;
}

function loadAccordionState(): AccordionState {
  try {
    const raw = localStorage.getItem(ACCORDION_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<AccordionState>;
      return {
        closed: Boolean(parsed.closed),
        skipped: Boolean(parsed.skipped),
        listingClosed: Boolean(parsed.listingClosed),
      };
    }
  } catch {
    // ignore storage errors
  }
  return { closed: false, skipped: false, listingClosed: false };
}

function saveAccordionState(state: AccordionState): void {
  try {
    localStorage.setItem(ACCORDION_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // ignore storage errors
  }
}

function getQuickActionStatuses(status: JobStatus): ReadonlySet<JobStatus> {
  if (status === 'shortlisted' || status === 'tailored') {
    return new Set<JobStatus>(['applied', 'skipped']);
  }
  if (status === 'applied' || status === 'assessment' || status === 'screening') {
    return new Set<JobStatus>(['interview', 'rejected']);
  }
  if (status === 'interview') {
    return new Set<JobStatus>(['offer', 'rejected']);
  }
  return new Set<JobStatus>();
}

function normCompany(name: string | undefined | null): string {
  return (name || '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function followUpInfo(iso: string | null | undefined): { overdue: boolean; label: string; title: string } | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const formatted = formatShortDate(iso);
  if (!formatted || formatted === '—') return null;
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dueStart = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const overdue = dueStart < todayStart;
  return {
    overdue,
    label: overdue ? `Overdue · ${formatted}` : `Due ${formatted}`,
    title: `Follow-up date: ${formatted}`,
  };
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
  const idPrefix = useId();
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const [openReferrerJobId, setOpenReferrerJobId] = useState<number | null>(null);
  const [showAddReferrerForm, setShowAddReferrerForm] = useState(false);
  const [refName, setRefName] = useState('');
  const [refRole, setRefRole] = useState('');
  const [refLinkedin, setRefLinkedin] = useState('');
  const [refType, setRefType] = useState('referral');
  const [refSaving, setRefSaving] = useState(false);
  const [sections, setSections] = useState<AccordionState>(() => loadAccordionState());
  const activePopoverRef = useRef<HTMLDivElement | null>(null);

  const setSectionOpen = (key: keyof AccordionState, open: boolean) => {
    setSections((prev) => {
      const next = { ...prev, [key]: open };
      saveAccordionState(next);
      return next;
    });
  };

  useEffect(() => {
    try {
      sessionStorage.setItem('job_applier_apps_tab_v1', tab);
    } catch {
      // ignore storage errors
    }
  }, [tab]);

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
      .filter((j) => PIPELINE_STATUSES.has(j.status))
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
      .filter((j) => REJECTED_CLOSED_STATUSES.has(j.status))
      .sort((a, b) => parseTimestamp(b.updated_at || b.discovered_at) - parseTimestamp(a.updated_at || a.discovered_at));
  }, [jobs]);

  const skippedJobs = useMemo(() => {
    return jobs
      .filter((j) => j.status === 'skipped')
      .sort((a, b) => parseTimestamp(b.updated_at || b.discovered_at) - parseTimestamp(a.updated_at || a.discovered_at));
  }, [jobs]);

  const listingClosedJobs = useMemo(() => {
    return jobs
      .filter((j) => Boolean(j.listing_closed))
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
      notify(`${job.company_name} — ${job.title}: moved to ${getStatusMeta(nextStatus).label}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update status', true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleSnoozeFollowUp = async (job: Job, days = 5) => {
    setBusyJobId(job.id);
    try {
      const nextFollowUp = new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();
      await api.updateJob(job.id, { follow_up_at: nextFollowUp });
      notify(`Snoozed follow-up for ${job.company_name} by +${days}d.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to snooze follow-up', true);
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

  const renderCollapsibleSection = (
    sectionKey: keyof AccordionState,
    title: string,
    emptyText: string,
    list: Job[],
    isOpen: boolean,
    restoreOptions: JobStatus[] = RESTORE_STATUSES,
  ) => {
    const panelId = `${idPrefix}-${sectionKey}-panel`;
    return (
      <section
        aria-label={title}
        style={{
          marginTop: 12,
          border: '1px solid var(--border)',
          borderRadius: 'var(--radius)',
          background: 'var(--surface)',
          overflow: 'hidden',
        }}
      >
        <button
          type="button"
          className="rd-apps-accordion-btn"
          aria-expanded={isOpen}
          aria-controls={panelId}
          onClick={() => setSectionOpen(sectionKey, !isOpen)}
        >
          {isOpen ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
          <span>{title}</span>
          <span
            className="tabular"
            style={{
              fontWeight: list.length === 0 ? 400 : 600,
              opacity: list.length === 0 ? 0.65 : 1,
            }}
          >
            ({list.length})
          </span>
        </button>
        {isOpen && (
          <div
            id={panelId}
            role="region"
            aria-label={`${title} list`}
            style={{ borderTop: '1px solid var(--border)', padding: list.length ? '8px 16px 12px' : '16px' }}
          >
            {list.length === 0 ? (
              <div className="muted" style={{ fontSize: 13 }}>{emptyText}</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {list.map((job) => {
                  const meta = getStatusMeta(job.status);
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
                        onClick={() => onOpenJob(job.id, list.map((j) => j.id))}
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
                        <div style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--text)', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                          <span>{job.title}</span>
                          {job.listing_closed && (
                            <span className="badge" style={{ background: 'var(--danger-soft)', color: 'var(--danger)', fontSize: 'var(--text-xs)' }}>
                              Listing Closed
                            </span>
                          )}
                          {job.skip_reason && job.status === 'skipped' && (
                            <span className="badge" style={{ background: 'var(--surface-alt)', color: 'var(--text-muted)', fontSize: 'var(--text-xs)' }}>
                              Reason: {job.skip_reason.replace('_', ' ')}
                            </span>
                          )}
                        </div>
                        <div className="muted" style={{ fontSize: 12 }}>
                          {job.company_name} · Updated {formatShortDate(job.updated_at)}
                        </div>
                      </button>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                        <span
                          className="rd-apps-stage-pill badge"
                          data-stage={job.status}
                          style={{ background: meta.softVar, color: meta.colorVar, textTransform: 'capitalize' }}
                        >
                          {meta.label}
                        </span>
                        <select
                          aria-label={`More status actions for ${job.title}`}
                          value=""
                          disabled={busyJobId === job.id}
                          onChange={(e) => {
                            const next = e.target.value as JobStatus;
                            if (next) handleMoveStatus(job.id, next);
                          }}
                          style={{ height: 30, fontSize: 12, width: 'auto', minWidth: 96, padding: '0 24px 0 9px' }}
                        >
                          <option value="">More…</option>
                          {restoreOptions.filter((s) => s !== job.status).map((s) => (
                            <option key={s} value={s}>{getStatusMeta(s).label}</option>
                          ))}
                        </select>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </section>
    );
  };

  const renderClosedSection = () => (
    <>
      {renderCollapsibleSection(
        'closed',
        'Closed / Rejected',
        'No rejected, withdrawn, or ghosted applications.',
        closedJobs,
        sections.closed,
        [...RESTORE_STATUSES, 'rejected', 'withdrawn', 'ghosted', 'skipped'],
      )}
      {renderCollapsibleSection(
        'skipped',
        'Skipped',
        'No skipped roles.',
        skippedJobs,
        sections.skipped,
        [...RESTORE_STATUSES, 'rejected', 'withdrawn', 'ghosted'],
      )}
      {renderCollapsibleSection(
        'listingClosed',
        'Listing Closed (All Statuses)',
        'No postings currently marked Listing Closed.',
        listingClosedJobs,
        sections.listingClosed,
        [...RESTORE_STATUSES, 'rejected', 'withdrawn', 'ghosted', 'skipped'],
      )}
    </>
  );

  const anySectionOpen = sections.closed || sections.skipped || sections.listingClosed;

  return (
    <div className="rd-apps">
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
            <strong
              className="tabular"
              style={{
                fontSize: 16,
                fontWeight: counts.contacts === 0 ? 400 : 700,
                color: counts.contacts === 0 ? 'var(--text-subtle)' : undefined,
              }}
            >
              {counts.contacts}
            </strong>
            <span className="muted" style={{ fontSize: 12.5 }}>Contacts</span>
          </div>
        </div>

        <TabBar
          idPrefix={`${idPrefix}-apps`}
          className="rd-apps-tabs"
          ariaLabel="Applications view"
          activeId={tab}
          onChange={onTabChange}
          items={[
            {
              id: 'list',
              label: (
                <>
                  <List size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
                  List
                </>
              ),
            },
            {
              id: 'board',
              label: (
                <>
                  <Kanban size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
                  Board
                </>
              ),
            },
            {
              id: 'contacts',
              label: (
                <>
                  <Users size={14} style={{ marginRight: 5, verticalAlign: -2 }} />
                  Contacts{' '}
                  <span
                    className="tabular"
                    style={{
                      fontWeight: contacts.length === 0 ? 400 : 600,
                      opacity: contacts.length === 0 ? 0.6 : 1,
                    }}
                  >
                    ({contacts.length})
                  </span>
                </>
              ),
            },
          ]}
        />
      </header>

      {tab === 'list' && (
        <div
          id={getTabPanelId(`${idPrefix}-apps`, 'list')}
          role="tabpanel"
          aria-labelledby={getTabId(`${idPrefix}-apps`, 'list')}
          style={{ minWidth: 0 }}
        >
          {activeJobs.length === 0 ? (
            <div className="rd-empty">
              Shortlist or apply to roles in Pipeline to track them here.
            </div>
          ) : (
            <div className="rd-apps-list">
              {activeJobs.map((job) => {
                const matchedContacts = getMatchedContacts(job);
                const followUp = followUpInfo(job.follow_up_at);
                const meta = getStatusMeta(job.status);
                const chance = job.match_details?.acceptance_score ?? job.match_score;
                const isPopoverOpen = openReferrerJobId === job.id;
                const referralHref = safeHttpUrl(buildReferralSearchUrl(job.company_name, job.enrichment?.referral_search_url));
                const isBusy = busyJobId === job.id;
                const shownQuick = getQuickActionStatuses(job.status);
                const moreOptions = MORE_STAGE_ORDER.filter((s) => s !== job.status && !shownQuick.has(s));

                return (
                  <div
                    key={job.id}
                    ref={isPopoverOpen ? activePopoverRef : undefined}
                    className="rd-apps-row"
                    style={{
                      position: 'relative',
                      flexDirection: 'column',
                      alignItems: 'stretch',
                      gap: 0,
                    }}
                  >
                    <div className="rd-apps-row-grid">
                      <button
                        type="button"
                        className="rd-apps-row-main"
                        onClick={() => onOpenJob(job.id, activeQueueIds)}
                        style={{
                          background: 'transparent',
                          border: 'none',
                          padding: 0,
                          textAlign: 'left',
                          cursor: 'pointer',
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

                      <div style={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
                        <span
                          className="rd-apps-stage-pill badge"
                          data-stage={job.status}
                          style={{ background: meta.softVar, color: meta.colorVar }}
                        >
                          {meta.label}
                        </span>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 5, minWidth: 0 }}>
                        {followUp ? (
                          <>
                            <span
                              className="badge tabular"
                              title={followUp.title}
                              style={{
                                background: followUp.overdue ? 'var(--danger-soft)' : 'var(--warning-soft)',
                                color: followUp.overdue ? 'var(--danger)' : 'var(--warning)',
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: 4,
                                fontSize: 'var(--text-xs)',
                                padding: '3px 8px',
                                maxWidth: '100%',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                            >
                              <Clock size={11} style={{ flexShrink: 0 }} />
                              <span>{followUp.label}</span>
                            </span>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm tabular"
                              disabled={isBusy}
                              title="Snooze follow-up by 5 days"
                              aria-label={`Snooze follow-up for ${job.company_name} by 5 days`}
                              onClick={() => void handleSnoozeFollowUp(job, 5)}
                              style={{ minHeight: 24, height: 24, padding: '0 6px', fontSize: 'var(--text-xs)', flexShrink: 0 }}
                            >
                              +5d
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm muted"
                            disabled={isBusy}
                            title="Set follow-up reminder for 5 days from now"
                            aria-label={`Schedule follow-up for ${job.company_name} in 5 days`}
                            onClick={() => void handleSnoozeFollowUp(job, 5)}
                            style={{ minHeight: 26, height: 26, padding: '0 7px', fontSize: 'var(--text-xs)', marginLeft: 'auto' }}
                          >
                            +5d
                          </button>
                        )}
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
                        <button
                          type="button"
                          className="btn btn-sm rd-apps-stage-action"
                          aria-expanded={isPopoverOpen}
                          aria-label={`Referrers for ${job.company_name} (${matchedContacts.length})`}
                          onClick={() => toggleReferrerPopover(job.id)}
                          style={{
                            width: '100%',
                            background: matchedContacts.length > 0 ? 'var(--success-soft)' : 'var(--surface-alt)',
                            color: matchedContacts.length > 0 ? 'var(--success)' : 'var(--text-muted)',
                            borderColor: matchedContacts.length > 0 ? 'transparent' : 'var(--border)',
                            fontWeight: matchedContacts.length > 0 ? 600 : 400,
                            padding: '0 8px',
                          }}
                        >
                          <Users size={12} />
                          Referrers{matchedContacts.length > 0 ? ` (${matchedContacts.length})` : ''}
                        </button>
                      </div>

                      <div className="rd-apps-row-actions">
                        {(job.status === 'shortlisted' || job.status === 'tailored') && (
                          <>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => onRequestMarkApplied(job)}
                            >
                              Mark Applied
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'skipped')}
                              style={{ color: 'var(--text-muted)' }}
                            >
                              Skip
                            </button>
                          </>
                        )}

                        {(job.status === 'applied' || job.status === 'assessment' || job.status === 'screening') && (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'interview')}
                              style={{ color: 'var(--success)' }}
                            >
                              Interview
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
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
                              className="btn btn-primary btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'offer')}
                            >
                              Offer
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleStatusUpdate(job, 'rejected')}
                              style={{ color: 'var(--danger)' }}
                            >
                              Rejected
                            </button>
                          </>
                        )}

                        <select
                          aria-label={`More status actions for ${job.title}`}
                          value=""
                          disabled={isBusy}
                          onChange={(e) => {
                            const next = e.target.value as JobStatus;
                            if (next) handleMoveStatus(job.id, next);
                          }}
                          style={{ height: 30, fontSize: 12, width: 84, minWidth: 84, padding: '0 22px 0 8px' }}
                        >
                          <option value="">More…</option>
                          {moreOptions.map((s) => (
                            <option key={s} value={s}>{getStatusMeta(s).label}</option>
                          ))}
                        </select>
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
                            {referralHref && (
                              <a
                                href={referralHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn btn-sm"
                                style={{ fontSize: 12, minHeight: 28 }}
                              >
                                <ExternalLink size={12} /> Find on LinkedIn
                              </a>
                            )}
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => setShowAddReferrerForm((v) => !v)}
                              style={{ fontSize: 12, minHeight: 28 }}
                            >
                              {showAddReferrerForm ? <X size={12} /> : <UserPlus size={12} />}
                              {showAddReferrerForm ? 'Cancel' : 'Add Referrer'}
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              aria-label="Close referrers panel"
                              onClick={() => {
                                setOpenReferrerJobId(null);
                                setShowAddReferrerForm(false);
                              }}
                              style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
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
                            {matchedContacts.map((c) => {
                              const cLinkedin = safeHttpUrl(c.linkedin_url);
                              const cEmail = safeMailtoHref(c.email);
                              return (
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
                                    {c.email && (
                                      <span className="muted">
                                        {' '}· {cEmail ? <a href={cEmail}>{c.email}</a> : c.email}
                                      </span>
                                    )}
                                  </div>
                                  {cLinkedin && (
                                    <a
                                      href={cLinkedin}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="btn btn-ghost btn-sm"
                                      style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
                                      title={`Open ${c.name} on LinkedIn`}
                                      aria-label={`Open ${c.name} on LinkedIn`}
                                    >
                                      <ExternalLink size={12} />
                                    </a>
                                  )}
                                </div>
                              );
                            })}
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
                              <label htmlFor={`${idPrefix}-ref-name-${job.id}`}>Name *</label>
                              <input
                                id={`${idPrefix}-ref-name-${job.id}`}
                                value={refName}
                                onChange={(e) => setRefName(e.target.value)}
                                placeholder="Full name"
                                required
                              />
                            </div>
                            <div className="field" style={{ flex: '1 1 150px' }}>
                              <label htmlFor={`${idPrefix}-ref-role-${job.id}`}>Role</label>
                              <input
                                id={`${idPrefix}-ref-role-${job.id}`}
                                value={refRole}
                                onChange={(e) => setRefRole(e.target.value)}
                                placeholder="Senior Engineer"
                              />
                            </div>
                            <div className="field" style={{ flex: '0 1 140px' }}>
                              <label htmlFor={`${idPrefix}-ref-type-${job.id}`}>Type</label>
                              <select
                                id={`${idPrefix}-ref-type-${job.id}`}
                                value={refType}
                                onChange={(e) => setRefType(e.target.value)}
                              >
                                <option value="referral">Referral</option>
                                <option value="hiring_manager">Hiring Manager</option>
                                <option value="recruiter">Recruiter</option>
                                <option value="peer">Peer</option>
                              </select>
                            </div>
                            <div className="field" style={{ flex: '1 1 200px' }}>
                              <label htmlFor={`${idPrefix}-ref-linkedin-${job.id}`}>LinkedIn URL</label>
                              <input
                                id={`${idPrefix}-ref-linkedin-${job.id}`}
                                value={refLinkedin}
                                onChange={(e) => setRefLinkedin(e.target.value)}
                                placeholder="https://linkedin.com/in/..."
                              />
                            </div>
                            <button
                              type="submit"
                              className="btn btn-primary btn-sm"
                              style={{ height: 'var(--control-h)' }}
                              disabled={refSaving || !refName.trim()}
                            >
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
        <div
          id={getTabPanelId(`${idPrefix}-apps`, 'board')}
          role="tabpanel"
          aria-labelledby={getTabId(`${idPrefix}-apps`, 'board')}
          style={{
            flex: '1 1 0%',
            minHeight: 0,
            minWidth: 0,
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            overflow: 'hidden',
          }}
        >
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

          <div
            style={{
              flexShrink: 0,
              maxHeight: anySectionOpen ? '34vh' : undefined,
              overflowY: anySectionOpen ? 'auto' : undefined,
            }}
          >
            {renderClosedSection()}
          </div>
        </div>
      )}

      {tab === 'contacts' && (
        <div
          id={getTabPanelId(`${idPrefix}-apps`, 'contacts')}
          role="tabpanel"
          aria-labelledby={getTabId(`${idPrefix}-apps`, 'contacts')}
        >
          <ContactsPage
            contacts={contacts}
            embedded
            onRefresh={onRefresh}
            notify={notify}
          />
        </div>
      )}
    </div>
  );
}
