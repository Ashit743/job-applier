import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Clock } from 'lucide-react';
import { KANBAN_STATUSES, type Job, type JobStatus } from '../types';
import { formatCompactDate, formatShortDate } from '../utils/dates';
import { isGoTrackJob } from '../utils/jobFilters';
import { companyInitials, getStatusMeta } from '../utils/jobMeta';
import { AtsBadge, ScorePill } from './StatusBadge';

const COL_PAGE_SIZE = 40;

interface Props {
  jobs: Job[];
  statuses?: JobStatus[];
  compact?: boolean;
  onOpenJob: (jobId: number) => void;
  onMoveStatus: (jobId: number, status: JobStatus) => void;
  onRequestMarkApplied?: (job: Job) => void;
}

function getDueBadge(iso: string | null | undefined): { overdue: boolean; label: string; title: string } | null {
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

export function KanbanBoard({
  jobs,
  statuses,
  compact = false,
  onOpenJob,
  onMoveStatus,
  onRequestMarkApplied,
}: Props) {
  const columns = statuses ?? KANBAN_STATUSES;
  const [dragOverCol, setDragOverCol] = useState<JobStatus | null>(null);
  const [draggingId, setDraggingId] = useState<number | null>(null);
  const [colLimits, setColLimits] = useState<Record<string, number>>({});
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollState, setScrollState] = useState<{ left: boolean; right: boolean }>({ left: false, right: false });

  const updateScrollAffordance = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const left = el.scrollLeft > 4;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4;
    setScrollState((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);

  useEffect(() => {
    updateScrollAffordance();
    const el = scrollRef.current;
    if (!el) return;
    const onResize = () => updateScrollAffordance();
    window.addEventListener('resize', onResize);
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(onResize);
      ro.observe(el);
    }
    return () => {
      window.removeEventListener('resize', onResize);
      ro?.disconnect();
    };
  }, [updateScrollAffordance, columns.length, jobs.length]);

  const { jobsByStatus, jobsById } = useMemo(() => {
    const grouped: Record<string, Job[]> = {};
    const byId = new Map<number, Job>();
    for (const s of columns) grouped[s] = [];
    for (const j of jobs) {
      byId.set(j.id, j);
      if (!grouped[j.status]) grouped[j.status] = [];
      grouped[j.status].push(j);
    }
    return { jobsByStatus: grouped, jobsById: byId };
  }, [jobs, columns]);

  const handleDrop = (e: React.DragEvent, status: JobStatus) => {
    e.preventDefault();
    setDragOverCol(null);
    const idStr = e.dataTransfer.getData('text/plain');
    const id = Number(idStr) || draggingId || 0;
    setDraggingId(null);
    if (!Number.isNaN(id) && id > 0) {
      const target = jobsById.get(id);
      if (target && target.status !== status) {
        if (status === 'applied' && onRequestMarkApplied) {
          onRequestMarkApplied(target);
          return;
        }
        onMoveStatus(id, status);
      }
    }
  };

  return (
    <div
      style={{
        position: 'relative',
        flex: '1 1 0%',
        minHeight: 0,
        minWidth: 0,
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div
        ref={scrollRef}
        onScroll={updateScrollAffordance}
        className={`kanban-wrap${compact ? ' kanban-compact' : ''}`}
        role="region"
        aria-label="Applications Kanban board"
      >
        {columns.map((status) => {
          const meta = getStatusMeta(status);
          const colJobs = jobsByStatus[status] || [];
          const colLimit = colLimits[status] ?? COL_PAGE_SIZE;
          const shownJobs = colJobs.slice(0, colLimit);
          const remaining = Math.max(0, colJobs.length - shownJobs.length);
          const isOver = dragOverCol === status;
          const draggingJob = draggingId !== null ? jobsById.get(draggingId) : undefined;
          const showDropHere = isOver && draggingJob && draggingJob.status !== status;

          return (
            <div
              key={status}
              className={`kanban-col${compact ? ' kanban-col-compact' : ''}${isOver ? ' drag-over' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                e.dataTransfer.dropEffect = 'move';
                if (dragOverCol !== status) setDragOverCol(status);
              }}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setDragOverCol((curr) => (curr === status ? null : curr));
                }
              }}
              onDrop={(e) => handleDrop(e, status)}
            >
              <div className="kanban-col-head">
                <span className="kanban-head-left">
                  {meta.label}
                </span>
                <span className="kanban-count">{colJobs.length}</span>
              </div>

              <div className="kanban-drop-body">
                {shownJobs.map((job) => {
                  const isGo = isGoTrackJob(job);
                  const chance = job.match_details?.acceptance_score ?? job.match_score;
                  const due = getDueBadge(job.follow_up_at);
                  const prioClass = due?.overdue
                    ? 'prio-overdue'
                    : isGo
                      ? 'prio-go'
                      : '';
                  return (
                    <article
                      key={job.id}
                      aria-label={`${job.title} at ${job.company_name}`}
                      className={`kanban-card${compact ? ' kanban-card-compact' : ''} ${prioClass} ${draggingId === job.id ? 'dragging' : ''}`}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData('text/plain', String(job.id));
                        e.dataTransfer.effectAllowed = 'move';
                        setDraggingId(job.id);
                      }}
                      onDragEnd={() => {
                        setDraggingId(null);
                        setDragOverCol(null);
                      }}
                    >
                      <button
                        type="button"
                        className="kanban-card-title-btn"
                        onClick={() => onOpenJob(job.id)}
                      >
                        <div className="kanban-card-title" title={job.title}>
                          {job.title}
                        </div>
                        <div className="kanban-card-company">
                          {job.company_name}
                          {job.work_mode && job.work_mode !== 'unknown' ? ` · ${job.work_mode}` : ''}
                        </div>
                        {due && (
                          <div style={{ marginBottom: 7 }}>
                            <span
                              className="badge tabular"
                              title={due.title}
                              style={{
                                background: due.overdue ? 'var(--danger-soft)' : 'var(--warning-soft)',
                                color: due.overdue ? 'var(--danger)' : 'var(--warning)',
                                fontSize: 'var(--text-xs)',
                                padding: '2px 7px',
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: 4,
                                whiteSpace: 'nowrap',
                              }}
                            >
                              <Clock size={11} aria-hidden="true" />
                              {due.label}
                            </span>
                          </div>
                        )}
                        <div className="kanban-card-foot">
                          <div className="kanban-card-tags">
                            <AtsBadge ats={job.ats_type} mono />
                            {job.enrichment?.healthcare_edge && (
                              <span
                                className="badge"
                                style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 'var(--text-xs)', padding: '2px 7px' }}
                              >
                                Health
                              </span>
                            )}
                            {isGo && (
                              <span
                                className="badge"
                                style={{ background: 'var(--info-soft)', color: 'var(--info)', fontSize: 'var(--text-xs)', padding: '2px 7px' }}
                              >
                                Go
                              </span>
                            )}
                          </div>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }} title={`Chance: ${chance}% · Fit: ${job.match_score}%`}>
                            <ScorePill score={chance} blocked={job.match_details?.blocked} />
                            <span className="kanban-avatar" title={job.company_name}>
                              {companyInitials(job.company_name)}
                            </span>
                          </div>
                        </div>
                      </button>
                      <div
                        style={{ marginTop: 8, paddingTop: 7, borderTop: '1px solid var(--rd-hairline)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}
                      >
                        <label htmlFor={`kb-move-${job.id}`} className="rd-sr-only">
                          Move {job.title} to stage
                        </label>
                        <select
                          id={`kb-move-${job.id}`}
                          aria-label={`Move ${job.title} at ${job.company_name} to stage`}
                          value={job.status}
                          onChange={(e) => {
                            const next = e.target.value as JobStatus;
                            if (next === job.status) return;
                            if (next === 'applied' && onRequestMarkApplied) {
                              onRequestMarkApplied(job);
                              return;
                            }
                            onMoveStatus(job.id, next);
                          }}
                          style={{ height: 26, fontSize: 11.5, padding: '0 24px 0 8px', width: '100%' }}
                        >
                          {columns.map((s) => (
                            <option key={s} value={s}>
                              {getStatusMeta(s).label}
                            </option>
                          ))}
                        </select>
                      </div>
                    </article>
                  );
                })}

                {remaining > 0 && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ width: '100%', marginTop: 6, justifyContent: 'center', fontSize: 12 }}
                    onClick={() => setColLimits((prev) => ({ ...prev, [status]: colLimit + COL_PAGE_SIZE }))}
                  >
                    Show {Math.min(COL_PAGE_SIZE, remaining)} more ({remaining} remaining)
                  </button>
                )}

                {colJobs.length === 0 ? (
                  <div className="kanban-empty-drop">
                    {showDropHere ? `Move to ${meta.label}` : 'Drop here'}
                  </div>
                ) : (
                  showDropHere && (
                    <div className="kanban-drop-banner">
                      Drop to move to {meta.label}
                    </div>
                  )
                )}
              </div>
            </div>
          );
        })}
      </div>

      {scrollState.left && (
        <div
          aria-hidden="true"
          style={{
            position: 'absolute',
            left: 0,
            top: 0,
            bottom: 12,
            width: 36,
            pointerEvents: 'none',
            background: 'linear-gradient(to right, var(--bg), transparent)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-start',
            paddingLeft: 4,
            color: 'var(--text-subtle)',
          }}
        >
          <ChevronLeft size={16} />
        </div>
      )}

      {scrollState.right && (
        <div
          aria-hidden="true"
          style={{
            position: 'absolute',
            right: 0,
            top: 0,
            bottom: 12,
            width: 44,
            pointerEvents: 'none',
            background: 'linear-gradient(to left, var(--bg) 20%, transparent)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-end',
            paddingRight: 4,
            color: 'var(--text-muted)',
          }}
        >
          <span
            style={{
              width: 24,
              height: 24,
              borderRadius: 999,
              background: 'var(--surface)',
              border: '1px solid var(--border)',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              boxShadow: 'var(--shadow-xs)',
            }}
          >
            <ChevronRight size={14} />
          </span>
        </div>
      )}
    </div>
  );
}
