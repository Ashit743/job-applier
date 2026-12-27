import { useMemo, useState } from 'react';
import type { OnDemandSyncResult, PruneResult, SyncStepLog } from '../../types';

const PAGE_SIZE = 100;

type LogFilter = 'all' | 'errors' | 'changes' | 'stages' | 'boards';

interface SyncLogPanelProps {
  logs: SyncStepLog[];
  running: boolean;
  summary: OnDemandSyncResult | null;
  pruneSummary: PruneResult | null;
  kafkaBoards: number;
  stats: {
    fetched: number;
    added: number;
    merged: number;
    filtered: number;
    aiOk: number;
    errors: number;
    cooldownSkipped: number;
  };
  errorsOnly: boolean;
  onErrorsOnlyChange: (v: boolean) => void;
}

export function SyncLogPanel({
  logs,
  running,
  summary,
  pruneSummary,
  kafkaBoards,
  stats,
  errorsOnly,
  onErrorsOnlyChange,
}: SyncLogPanelProps) {
  const [filter, setFilter] = useState<LogFilter>('all');
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(PAGE_SIZE);

  const effFilter: LogFilter = errorsOnly ? 'errors' : filter;
  const qLower = query.trim().toLowerCase();

  // Single-pass counts + filtered list
  const { counts, filtered } = useMemo(() => {
    let errCnt = 0;
    let chgCnt = 0;
    let boardCnt = 0;
    const out: SyncStepLog[] = [];

    for (const l of logs) {
      const isErrOrWarn = l.status !== 'ok';
      const hasChange = l.added > 0 || l.merged > 0 || l.expired > 0;
      const isBoard = l.stage === 'kafka_ingest';
      if (isErrOrWarn) errCnt += 1;
      if (hasChange) chgCnt += 1;
      if (isBoard) boardCnt += 1;

      if (effFilter === 'errors' && !isErrOrWarn) continue;
      if (effFilter === 'changes' && !hasChange) continue;
      if (effFilter === 'stages' && isBoard) continue;
      if (effFilter === 'boards' && !isBoard) continue;
      if (qLower) {
        const hay = `${l.label} ${l.stage} ${l.status} ${l.error || ''} ${l.note || ''}`.toLowerCase();
        if (!hay.includes(qLower)) continue;
      }
      out.push(l);
    }

    return {
      counts: { all: logs.length, errors: errCnt, changes: chgCnt, boards: boardCnt },
      filtered: out,
    };
  }, [logs, effFilter, qLower]);

  const shown = filtered.slice(0, limit);
  const remaining = Math.max(0, filtered.length - shown.length);

  return (
    <div style={{ marginTop: 10 }}>
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 12, alignItems: 'center' }}>
        <span>Fetched: <strong className="tabular">{stats.fetched}</strong></span>
        <span style={{ color: 'var(--success)' }}>+New: <strong className="tabular">{stats.added}</strong></span>
        <span>Merged: <strong className="tabular">{stats.merged}</strong></span>
        <span>Filtered: <strong className="tabular">{stats.filtered}</strong></span>
        <span>AI Verified: <strong className="tabular">{stats.aiOk}</strong></span>
        <span style={{ color: stats.errors > 0 ? 'var(--danger)' : 'var(--text-muted)' }}>
          Errors: <strong className="tabular">{stats.errors}</strong>
        </span>
        {stats.cooldownSkipped > 0 && (
          <span style={{ color: 'var(--warning)' }}>
            Cooldown/Skipped: <strong className="tabular">{stats.cooldownSkipped}</strong>
          </span>
        )}
      </div>

      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8, alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5 }}>
        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
          {(
            [
              ['all', `All (${counts.all})`],
              ['errors', `Issues (${counts.errors})`],
              ['changes', `Changes (${counts.changes})`],
              ['stages', 'Stages'],
              ['boards', `Boards (${counts.boards})`],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`btn btn-sm ${effFilter === key ? 'btn-primary' : 'btn-ghost'}`}
              style={{ padding: '2px 8px', fontSize: 'var(--text-xs)', minHeight: 26 }}
              onClick={() => {
                onErrorsOnlyChange(key === 'errors');
                setFilter(key);
                setLimit(PAGE_SIZE);
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          <input
            type="search"
            aria-label="Filter sync logs"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setLimit(PAGE_SIZE);
            }}
            placeholder="Filter company, portal, error…"
            style={{ height: 28, padding: '0 8px', fontSize: 11.5, minWidth: 190 }}
          />
          <span className="muted tabular">
            {shown.length}/{filtered.length}
          </span>
        </div>
      </div>

      <div
        className="rd-inset"
        style={{
          marginTop: 8,
          maxHeight: 380,
          overflowY: 'auto',
          padding: '6px 10px',
          fontSize: 12,
          border: '1px solid var(--rd-hairline)',
        }}
      >
        {shown.length === 0 ? (
          <div className="muted" style={{ padding: '4px 0' }}>
            {running ? 'Waiting for matching log entries…' : 'No log entries match this filter.'}
          </div>
        ) : (
          shown.map((l, i) => {
            const isBoard = l.stage === 'kafka_ingest';
            const badgeBg =
              l.status === 'ok'
                ? 'var(--success-soft)'
                : l.status === 'error'
                  ? 'var(--danger-soft)'
                  : 'var(--warning-soft)';
            const badgeFg =
              l.status === 'ok'
                ? 'var(--success)'
                : l.status === 'error'
                  ? 'var(--danger)'
                  : 'var(--warning)';
            return (
              <div
                key={`${l.stage}-${l.label}-${l.index}-${i}`}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '4px 0',
                  borderBottom: i === shown.length - 1 ? 'none' : '1px solid var(--rd-hairline)',
                  alignItems: 'baseline',
                }}
              >
                <div style={{ minWidth: 0, flex: 1, overflowWrap: 'anywhere' }}>
                  <span
                    className="badge"
                    style={{
                      marginRight: 6,
                      fontSize: 'var(--text-xs)',
                      padding: '1px 6px',
                      background: badgeBg,
                      color: badgeFg,
                    }}
                  >
                    {l.status.toUpperCase()}
                  </span>
                  <span
                    className="badge rd-chip-neutral"
                    title={`Raw stage: ${l.stage}`}
                    style={{ marginRight: 6, fontSize: 'var(--text-xs)', padding: '1px 6px' }}
                  >
                    {isBoard ? 'BOARD' : l.stage.replace(/_/g, ' ')}
                  </span>
                  <strong>{l.label}</strong>
                  {l.error && <span style={{ color: 'var(--danger)', marginLeft: 6 }}>— {l.error}</span>}
                  {!l.error && l.note && <span className="muted" style={{ marginLeft: 6 }}>— {l.note}</span>}
                  {!l.error && (l.stage.startsWith('fetch_') || isBoard) && (
                    <span className="muted tabular" style={{ marginLeft: 6 }}>
                      {l.note ? '· ' : ''}fetched {l.fetched} ·{' '}
                      <span style={{ color: l.added > 0 ? 'var(--success)' : undefined, fontWeight: l.added > 0 ? 600 : undefined }}>
                        +{l.added} new
                      </span>{' '}
                      · {l.merged} merged · {l.filtered_out} filtered
                      {l.expired > 0 ? ` · ${l.expired} closed` : ''}
                    </span>
                  )}
                </div>
                <span className="muted tabular" style={{ flexShrink: 0 }}>{l.duration_ms}ms</span>
              </div>
            );
          })
        )}
      </div>

      {remaining > 0 && (
        <div style={{ marginTop: 8, display: 'flex', justifyContent: 'center' }}>
          <button
            type="button"
            className="btn btn-sm"
            style={{ minHeight: 28 }}
            onClick={() => setLimit((n) => n + PAGE_SIZE)}
          >
            Show {Math.min(PAGE_SIZE, remaining)} more ({remaining} remaining)
          </button>
        </div>
      )}

      {pruneSummary && (
        <div className="muted" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--rd-hairline)' }}>
          Cleanup removed <strong>{pruneSummary.deleted_total}</strong> job(s) (inactive: {pruneSummary.deleted_inactive}, expired: {pruneSummary.deleted_expired}, old: {pruneSummary.deleted_old}).
        </div>
      )}

      {summary && (
        <div className="muted tabular" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--rd-hairline)' }}>
          Summary: {kafkaBoards > 0 ? `${kafkaBoards} board(s) + ` : `${summary.ats_boards_synced} ATS + ${summary.enterprise_portals_synced || 0} portals + `}
          {summary.queries_run} queries · +{stats.added} new · {stats.merged} merged · {summary.deleted_total} deleted · {stats.aiOk} AI-verified · {stats.errors} error(s).
        </div>
      )}
    </div>
  );
}
