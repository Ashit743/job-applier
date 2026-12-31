import { useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Clock,
  Kanban,
  List,
  Users,
} from 'lucide-react';
import { api } from '../api';
import { useEscapeStack } from '../hooks/useEscapeStack';
import type { Contact, Job, JobStatus } from '../types';
import type { AppliedCaptureDefaults } from '../components/AppliedCaptureModal';
import { CompanyReferrersPanel } from '../components/CompanyReferrersPanel';
import { KanbanBoard } from '../components/KanbanBoard';
import { AtsBadge, ScorePill } from '../components/StatusBadge';
import { TabBar, getTabId, getTabPanelId } from '../components/Tabs';
import { ContactsPage } from './ContactsPage';
import { formatCompactDate, formatShortDate, getIstFollowUpIsoPlusDays } from '../utils/dates';
import { PIPELINE_STATUSES, REJECTED_CLOSED_STATUSES } from '../utils/jobFilters';
import { getStatusMeta } from '../utils/jobMeta';
import { safeHttpUrl } from '../utils/urls';

export type ApplicationsTab = 'list' | 'board' | 'contacts';
type AppListFilter = 'all' | 'overdue' | 'referral_requested' | 'applied' | 'interview';

interface Props {
  jobs: Job[];
  contacts: Contact[];
  tab: ApplicationsTab;
  onTabChange: (t: ApplicationsTab) => void;
  onNavigatePipeline?: () => void;
  onOpenJob: (id: number, queueIds?: number[]) => void;
  onRequestMarkApplied: (job: Job, defaults?: AppliedCaptureDefaults) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

const ACTIVE_STATUSES: JobStatus[] = [
  'shortlisted',
  'tailored',
  'referral_requested',
  'applied',
  'assessment',
  'screening',
  'interview',
  'offer',
];

const PRE_APPLIED_SET: ReadonlySet<JobStatus> = new Set([
  'discovered',
  'shortlisted',
  'tailored',
  'referral_requested',
]);

const STAGE_PRIORITY: Record<JobStatus, number> = {
  offer: 0,
  interview: 1,
  screening: 2,
  assessment: 3,
  applied: 4,
  tailored: 5,
  referral_requested: 6,
  shortlisted: 7,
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
  if (status === 'referral_requested') {
    return new Set<JobStatus>(['applied']);
  }
  if (status === 'applied' || status === 'assessment' || status === 'screening') {
    return new Set<JobStatus>(['screening', 'interview', 'rejected']);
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
  const formatted = formatCompactDate(iso);
  const fullFormatted = formatShortDate(iso);
  if (!formatted || formatted === '—') return null;
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dueStart = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const overdue = dueStart < todayStart;
  return {
    overdue,
    label: overdue ? `Overdue · ${formatted}` : `Due ${formatted}`,
    title: `Follow-up date: ${fullFormatted || formatted}`,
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
  onNavigatePipeline,
  onOpenJob,
  onRequestMarkApplied,
  onRefresh,
  notify,
}: Props) {
  const idPrefix = useId();
  const [busyJobId, setBusyJobId] = useState<number | null>(null);
  const [listFilter, setListFilter] = useState<AppListFilter>('all');
  const [openReferrerJobId, setOpenReferrerJobId] = useState<number | null>(null);
  const [sections, setSections] = useState<AccordionState>(() => ({
    ...loadAccordionState(),
    closed: false,
  }));
  const activePopoverRef = useRef<HTMLDivElement | null>(null);
  const referrerTriggerRefs = useRef<Map<number, HTMLButtonElement>>(new Map());

  const setSectionOpen = (key: keyof AccordionState, open: boolean) => {
    setSections((prev) => {
      const next = { ...prev, [key]: open };
      saveAccordionState(next);
      return next;
    });
  };

  const closeReferrerPopover = () => {
    const prevId = openReferrerJobId;
    setOpenReferrerJobId(null);
    if (prevId !== null) {
      requestAnimationFrame(() => referrerTriggerRefs.current.get(prevId)?.focus());
    }
  };

  useEscapeStack(openReferrerJobId !== null, closeReferrerPopover);

  useEffect(() => {
    if (openReferrerJobId === null) return;
    const onMouseDown = (e: MouseEvent) => {
      if (activePopoverRef.current && !activePopoverRef.current.contains(e.target as Node)) {
        setOpenReferrerJobId(null);
      }
    };
    document.addEventListener('mousedown', onMouseDown);
    return () => document.removeEventListener('mousedown', onMouseDown);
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
    let referralRequested = 0;
    let overdue = 0;
    let interviewsOffers = 0;
    for (const j of activeJobs) {
      if (j.status === 'referral_requested') referralRequested += 1;
      if (j.status === 'applied' || j.status === 'assessment' || j.status === 'screening') applied += 1;
      if (j.status === 'interview' || j.status === 'offer') interviewsOffers += 1;
      if (followUpInfo(j.follow_up_at)?.overdue) overdue += 1;
    }
    return {
      active: activeJobs.length,
      applied,
      referralRequested,
      overdue,
      interviewsOffers,
      contacts: contacts.length,
    };
  }, [activeJobs, contacts.length]);

  const filteredActiveJobs = useMemo(() => {
    if (listFilter === 'overdue') return activeJobs.filter((j) => Boolean(followUpInfo(j.follow_up_at)?.overdue));
    if (listFilter === 'referral_requested') return activeJobs.filter((j) => j.status === 'referral_requested');
    if (listFilter === 'applied') {
      return activeJobs.filter((j) => j.status === 'applied' || j.status === 'assessment' || j.status === 'screening');
    }
    if (listFilter === 'interview') return activeJobs.filter((j) => j.status === 'interview' || j.status === 'offer');
    return activeJobs;
  }, [activeJobs, listFilter]);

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

  const handleSnoozeFollowUp = async (job: Job, days = 5, timelineNote?: string) => {
    setBusyJobId(job.id);
    try {
      const nextFollowUp = getIstFollowUpIsoPlusDays(days);
      await api.updateJob(job.id, { follow_up_at: nextFollowUp });
      if (timelineNote) {
        try {
          await api.addTimelineEvent(job.id, 'follow_up', timelineNote);
        } catch {
          // non-blocking
        }
      }
      notify(`Snoozed follow-up for ${job.company_name} by +${days}d.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to snooze follow-up', true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleHeardBack = async (job: Job) => {
    setBusyJobId(job.id);
    try {
      await api.updateJob(job.id, { status: 'screening' });
      try {
        await api.addTimelineEvent(job.id, 'status_change', 'Candidate heard back — moved to screening');
      } catch {
        // non-blocking
      }
      notify(`${job.company_name} moved to Screening.`);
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
      onRequestMarkApplied(
        target,
        target.status === 'referral_requested'
          ? { initialHadReferral: true, initialChannel: 'Referral' }
          : undefined,
      );
      return;
    }
    void handleStatusUpdate(target, status);
  };

  const toggleReferrerPopover = (jobId: number) => {
    setOpenReferrerJobId((curr) => (curr === jobId ? null : jobId));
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
          {activeJobs.length > 0 && (
            <div className="quick-pills" role="group" aria-label="Filter active applications" style={{ marginBottom: 10 }}>
              {(
                [
                  { id: 'all', label: `All Active (${counts.active})` },
                  { id: 'overdue', label: `Overdue (${counts.overdue})` },
                  { id: 'referral_requested', label: `Asked for Referral (${counts.referralRequested})` },
                  { id: 'applied', label: `Applied (${counts.applied})` },
                  { id: 'interview', label: `Interviews (${counts.interviewsOffers})` },
                ] as const
              ).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`pill-btn ${listFilter === p.id ? 'active' : ''}`}
                  aria-pressed={listFilter === p.id}
                  onClick={() => setListFilter(p.id)}
                  style={{ minHeight: 28, padding: '0 11px', fontSize: 12 }}
                >
                  {p.label}
                </button>
              ))}
            </div>
          )}

          {activeJobs.length === 0 ? (
            <div className="rd-card rd-empty">
              <div style={{ marginBottom: 6 }}>Shortlist, ask for a referral, or apply to roles in Pipeline to track them here.</div>
              {onNavigatePipeline && (
                <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} onClick={onNavigatePipeline}>
                  Go to Pipeline
                </button>
              )}
            </div>
          ) : filteredActiveJobs.length === 0 ? (
            <div className="rd-card rd-empty">
              <div style={{ marginBottom: 6 }}>No active applications match this filter.</div>
              <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => setListFilter('all')}>
                Show All Active
              </button>
            </div>
          ) : (
            <div className="rd-apps-list">
              {filteredActiveJobs.map((job) => {
                const matchedContacts = getMatchedContacts(job);
                const followUp = followUpInfo(job.follow_up_at);
                const meta = getStatusMeta(job.status);
                const chance = job.match_details?.acceptance_score ?? job.match_score;
                const isPopoverOpen = openReferrerJobId === job.id;
                const applyUrl = safeHttpUrl(job.apply_url || job.canonical_url);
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
                    <div className={`rd-apps-row-grid${job.status === 'referral_requested' ? ' rd-apps-row-grid-referral' : ''}`}>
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
                          ref={(el) => {
                            if (el) referrerTriggerRefs.current.set(job.id, el);
                            else referrerTriggerRefs.current.delete(job.id);
                          }}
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

                        {job.status === 'referral_requested' && (
                          <>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() =>
                                onRequestMarkApplied(job, {
                                  initialHadReferral: true,
                                  initialChannel: 'Referral',
                                })
                              }
                            >
                              Got Referral → Applied
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => {
                                if (applyUrl) window.open(applyUrl, '_blank', 'noopener,noreferrer');
                                onRequestMarkApplied(job, {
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
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleSnoozeFollowUp(job, 2, 'Nudged referral follow-up +2d')}
                            >
                              Nudge (+2d)
                            </button>
                          </>
                        )}

                        {(job.status === 'applied' || job.status === 'assessment' || job.status === 'screening') && (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm rd-apps-stage-action"
                              disabled={isBusy}
                              onClick={() => void handleSnoozeFollowUp(job, 5, 'Marked followed up from Applications')}
                            >
                              Followed Up
                            </button>
                            {job.status !== 'screening' && (
                              <button
                                type="button"
                                className="btn btn-sm rd-apps-stage-action"
                                disabled={isBusy}
                                onClick={() => void handleHeardBack(job)}
                                style={{ color: 'var(--primary)' }}
                              >
                                Heard Back
                              </button>
                            )}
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
                        role="dialog"
                        aria-label={`Referrers at ${job.company_name}`}
                        style={{ marginTop: 10, width: '100%' }}
                      >
                        <CompanyReferrersPanel
                          job={job}
                          contacts={matchedContacts}
                          allowQuickStub
                          onClose={closeReferrerPopover}
                          onSaved={onRefresh}
                          notify={notify}
                        />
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
