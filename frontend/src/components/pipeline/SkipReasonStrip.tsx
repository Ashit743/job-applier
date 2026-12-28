import { Undo2, X } from 'lucide-react';
import type { SkipReason } from '../../types';

export const SKIP_REASON_CHIPS: { value: SkipReason; label: string }[] = [
  { value: 'stack', label: 'Stack' },
  { value: 'yoe', label: 'YOE' },
  { value: 'comp', label: 'Comp' },
  { value: 'stale', label: 'Stale' },
  { value: 'company', label: 'Company' },
  { value: 'role', label: 'Role' },
];

interface SkipReasonStripProps {
  companyName: string;
  busy: boolean;
  onTag: (reason: SkipReason) => void;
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
            key={chip.value}
            type="button"
            className="btn btn-sm"
            disabled={busy}
            onClick={() => onTag(chip.value)}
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
