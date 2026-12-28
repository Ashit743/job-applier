import { JOB_STATUSES, type JobStatus, type ResumeVariant } from '../../types';
import { getStatusMeta } from '../../utils/jobMeta';
import { InlineConfirm } from '../InlineConfirm';

interface BulkActionBarProps {
  selectedCount: number;
  bulkStatus: JobStatus;
  onBulkStatusChange: (status: JobStatus) => void;
  bulkResumeId: string;
  onBulkResumeIdChange: (v: string) => void;
  bulkFollowUpDate: string;
  onBulkFollowUpDateChange: (v: string) => void;
  resumes: ResumeVariant[];
  busy: boolean;
  onApply: () => void | Promise<void>;
  onClear: () => void;
}

export function BulkActionBar({
  selectedCount,
  bulkStatus,
  onBulkStatusChange,
  bulkResumeId,
  onBulkResumeIdChange,
  bulkFollowUpDate,
  onBulkFollowUpDateChange,
  resumes,
  busy,
  onApply,
  onClear,
}: BulkActionBarProps) {
  if (selectedCount === 0) return null;
  const bulkNeedsConfirm = bulkStatus === 'applied' || bulkStatus === 'skipped' || bulkStatus === 'rejected';
  const statusLabel = getStatusMeta(bulkStatus).label;

  return (
    <div
      className="card"
      role="region"
      aria-label="Bulk job actions"
      style={{ padding: '10px 14px', display: 'flex', flexDirection: 'column', gap: 8 }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span className="tabular" style={{ fontWeight: 600 }}>{selectedCount} selected</span>
        <select
          aria-label="Bulk target status"
          value={bulkStatus}
          onChange={(e) => onBulkStatusChange(e.target.value as JobStatus)}
          style={{ height: 30, fontSize: 12 }}
        >
          {JOB_STATUSES.map((s) => (
            <option key={s} value={s}>{getStatusMeta(s).label}</option>
          ))}
        </select>

        {bulkStatus === 'applied' && (
          <>
            <select
              aria-label="Bulk application resume"
              value={bulkResumeId}
              onChange={(e) => onBulkResumeIdChange(e.target.value)}
              style={{ height: 30, fontSize: 12, maxWidth: 200 }}
            >
              <option value="">Resume (optional)</option>
              {resumes.map((r) => (
                <option key={r.id} value={String(r.id)}>
                  {r.name}
                </option>
              ))}
            </select>
            <input
              type="date"
              aria-label="Bulk follow-up date"
              value={bulkFollowUpDate}
              onChange={(e) => onBulkFollowUpDateChange(e.target.value)}
              style={{ height: 30, fontSize: 12 }}
            />
          </>
        )}

        {bulkNeedsConfirm ? (
          <InlineConfirm
            label="Apply Status"
            confirmLabel={`Mark ${selectedCount} ${statusLabel}`}
            variant={bulkStatus === 'rejected' ? 'danger' : bulkStatus === 'skipped' ? 'warning' : 'secondary'}
            disabled={busy}
            onConfirm={onApply}
            ariaLabel={`Confirm bulk status change to ${statusLabel}`}
          />
        ) : (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            style={{ minHeight: 28 }}
            disabled={busy}
            onClick={() => void onApply()}
          >
            {busy ? 'Updating…' : 'Apply Status'}
          </button>
        )}
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          style={{ minHeight: 28 }}
          disabled={busy}
          onClick={onClear}
        >
          Clear
        </button>
      </div>
      {bulkStatus === 'applied' && (
        <div className="muted" style={{ fontSize: 11.5 }}>
          Marks {selectedCount} role(s) applied in a single batch using the optional resume &amp; follow-up date above.
        </div>
      )}
    </div>
  );
}
