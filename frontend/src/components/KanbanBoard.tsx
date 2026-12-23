import React, { useMemo, useState } from 'react';
import { KANBAN_STATUSES, type Job, type JobStatus } from '../types';
import { isGoTrackJob } from '../utils/jobFilters';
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

const COL_META: Record<string, { label: string; accent: string }> = {
  discovered: { label: 'Discovered', accent: '#64748b' },
  shortlisted: { label: 'Shortlisted', accent: '#d97706' },
  tailored: { label: 'Tailored', accent: '#7c3aed' },
  applied: { label: 'Applied', accent: '#0b57d0' },
  assessment: { label: 'Assessment', accent: '#0891b2' },
  screening: { label: 'Screening', accent: '#2563eb' },
  interview: { label: 'Interview', accent: '#137333' },
  offer: { label: 'Offer', accent: '#059669' },
  rejected: { label: 'Rejected', accent: '#c5221f' },
};

function companyInitials(name: string): string {
  const parts = (name || '?').trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return (parts[0] || '?').slice(0, 2).toUpperCase();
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
    <div className={`kanban-wrap${compact ? ' kanban-compact' : ''}`} role="region" aria-label="Job pipeline Kanban board">
      {columns.map((status) => {
        const meta = COL_META[status] || { label: status, accent: '#64748b' };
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
            <div className="kanban-col-head" style={{ borderTopColor: meta.accent }}>
              <span className="kanban-head-left">
                {meta.label}
              </span>
              <span className="kanban-count">{colJobs.length}</span>
            </div>

            <div className="kanban-drop-body">
              {shownJobs.map((job) => {
                const isGo = isGoTrackJob(job);
                const chance = job.match_details?.acceptance_score ?? job.match_score;
                const prioClass = isGo
                  ? 'prio-go'
                  : chance >= 75
                    ? 'prio-high'
                    : chance >= 55
                      ? 'prio-mid'
                      : '';
                return (
                  <div
                    key={job.id}
                    role="button"
                    tabIndex={0}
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
                    onClick={() => onOpenJob(job.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onOpenJob(job.id);
                      }
                    }}
                  >
                    <div className="kanban-card-title" title={job.title}>
                      {job.title}
                    </div>
                    <div className="kanban-card-company">
                      {job.company_name}
                      {job.work_mode && job.work_mode !== 'unknown' ? ` · ${job.work_mode}` : ''}
                    </div>
                    <div className="kanban-card-foot">
                      <div className="kanban-card-tags">
                        <AtsBadge ats={job.ats_type} />
                        {job.enrichment?.healthcare_edge && (
                          <span
                            className="badge"
                            style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 10, padding: '2px 7px' }}
                          >
                            Health
                          </span>
                        )}
                        {isGo && (
                          <span
                            className="badge"
                            style={{ background: 'var(--info-soft)', color: 'var(--info)', fontSize: 10, padding: '2px 7px' }}
                          >
                            Go
                          </span>
                        )}
                      </div>
                      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }} title={`Acceptability Chance: ${chance}% · Rule Fit: ${job.match_score}%`}>
                        <ScorePill score={chance} blocked={job.match_details?.blocked} />
                        <span className="kanban-avatar" title={job.company_name}>
                          {companyInitials(job.company_name)}
                        </span>
                      </div>
                    </div>
                  </div>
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
  );
}
