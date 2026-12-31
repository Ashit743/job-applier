import { Undo2, X } from 'lucide-react';
import type { SkipReason } from '../../types';

export interface SkipReasonChip {
  value: SkipReason;
  label: string;
  timelineNote?: string;
}

export const SKIP_REASON_CHIPS: SkipReasonChip[] = [
  { value: 'stack', label: 'Stack' },
  { value: 'yoe', label: 'YOE' },
  { value: 'comp', label: 'Comp' },
  { value: 'work_mode', label: 'Work Mode' },
  { value: 'company', label: 'Company' },
  { value: 'other', label: 'Already Applied', timelineNote: 'Skipped: already applied externally' },
];

interface SkipReasonStripProps {
  companyName: string;
  busy: boolean;
  onTag: (reason: SkipReason, chip?: SkipReasonChip) => void;
  onUndo: () => void;
  onDismiss: () => void;
}

export function SkipReasonStrip({ companyName, busy, onTag, onUndo, onDismiss }: SkipReasonStripProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 8,
        flexWrap: 'wrap',
        padding: '6px 12px',
        borderRadius: 10,
        border: '1px solid var(--rd-hairline-strong)',
        background: 'var(--surface)',
        fontSize: 12,
        flexShrink: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0 }}>
        <span className="muted" style={{ whiteSpace: 'nowrap' }}>
          Skipped <strong style={{ color: 'var(--text)' }}>{companyName}</strong> — why?
        </span>
        {SKIP_REASON_CHIPS.map((chip) => (
          <button
            key={chip.label}
            type="button"
            className="btn btn-sm"
            disabled={busy}
            onClick={() => onTag(chip.value, chip)}
            style={{
              minHeight: 28,
              height: 28,
              padding: '0 10px',
              fontSize: 11.5,
              fontWeight: 500,
            }}
          >
            {chip.label}
          </button>
        ))}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={busy}
          onClick={onUndo}
          style={{ minHeight: 28, height: 28, padding: '0 8px', fontSize: 11.5 }}
        >
          <Undo2 size={12} aria-hidden="true" /> Undo
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-label="Dismiss skip reason prompt"
          onClick={onDismiss}
          style={{ minHeight: 28, height: 28, minWidth: 28, padding: 0 }}
        >
          <X size={13} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
