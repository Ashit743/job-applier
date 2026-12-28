import { Sparkles, X } from 'lucide-react';
import { useSync } from '../../context/SyncContext';

interface GeminiProgressBannerProps {
  unverifiedCount: number;
}

/**
 * Standalone useSync() consumer for Gemini verification summary/error states.
 * While running, live progress is displayed directly inside the sidebar banner
 * and compactly on Pipeline's "Verify All" button to avoid duplicate persistent banners.
 */
export function GeminiProgressBanner({ unverifiedCount }: GeminiProgressBannerProps) {
  const sync = useSync();
  const gTask = sync.geminiTask;
  if (sync.geminiRunning) return null;
  if (gTask.status !== 'completed' && gTask.status !== 'cancelled' && gTask.status !== 'failed') {
    return null;
  }

  const gLogs = gTask.logs || [];
  const gSummary = gTask.summary && typeof gTask.summary === 'object' ? (gTask.summary as Record<string, unknown>) : null;
  const gMatchCnt = gSummary
    ? Number(gSummary.verified ?? 0)
    : gLogs.filter((l) => l.status === 'ok' && l.filtered_out === 0).length;
  const gMismatchCnt = gSummary
    ? Number(gSummary.flagged_mismatch ?? 0)
    : gLogs.filter((l) => l.status === 'ok' && l.filtered_out > 0).length;
  const gErrCnt = gSummary
    ? Array.isArray(gSummary.errors)
      ? gSummary.errors.length
      : Number(gSummary.error_count ?? 0)
    : gLogs.filter((l) => l.status === 'error').length;

  return (
    <div
      className="card"
      role={gTask.status === 'failed' ? 'alert' : 'status'}
      style={{
        padding: '8px 12px',
        flexShrink: 0,
        borderColor:
          gTask.status === 'failed'
            ? 'var(--danger)'
            : gTask.status === 'cancelled'
              ? 'var(--warning)'
              : 'var(--success)',
        background:
          gTask.status === 'failed'
            ? 'var(--danger-soft)'
            : gTask.status === 'cancelled'
              ? 'var(--warning-soft)'
              : 'var(--success-soft)',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 8,
          fontSize: 12,
          flexWrap: 'wrap',
        }}
      >
        <span>
          <strong>
            {gTask.status === 'failed'
              ? 'Gemini Verification failed'
              : gTask.status === 'cancelled'
                ? `Gemini Verification paused (${gTask.done}/${gTask.total})`
                : `Gemini Verification complete (${gTask.done}/${gTask.total})`}
          </strong>
          <span style={{ marginLeft: 8, opacity: 0.9 }}>
            {gTask.status === 'failed'
              ? `· ${gTask.error}`
              : `· ${gMatchCnt} Match · ${gMismatchCnt} Mismatch${gErrCnt ? ` · ${gErrCnt} error(s)` : ''}`}
          </span>
        </span>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {unverifiedCount > 0 && (
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => void sync.startVerifyAi(0)}
              style={{ minHeight: 28, height: 28 }}
            >
              <Sparkles size={11} aria-hidden="true" /> Resume ({unverifiedCount})
            </button>
          )}
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => void sync.clearGeminiLogs()}
            aria-label="Dismiss Gemini status"
            style={{ padding: '0 6px', minHeight: 28, height: 28, minWidth: 28 }}
          >
            <X size={13} aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}
