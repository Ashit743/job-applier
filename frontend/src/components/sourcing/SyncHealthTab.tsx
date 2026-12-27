import { useState } from 'react';
import { api } from '../../api';
import type { SourcingStatus, SyncRunItem } from '../../types';
import { InlineConfirm } from '../InlineConfirm';

interface ParsedPageLogs {
  pages?: Array<{
    page: number;
    offset: number;
    returned: number;
    matched?: number | null;
    total_available?: number | null;
    label?: string;
    note?: string;
  }>;
  pages_fetched?: number;
  total_returned?: number;
  total_available?: number | null;
  stop_reason?: string;
  truncated?: boolean;
}

function PageLogsDetails({ rawJson }: { rawJson?: string }) {
  const [parsed, setParsed] = useState<ParsedPageLogs | null | undefined>(undefined);
  if (!rawJson || rawJson === '{}') return null;

  const handleToggle = (e: React.SyntheticEvent<HTMLDetailsElement>) => {
    if (!e.currentTarget.open || parsed !== undefined) return;
    try {
      const obj = JSON.parse(rawJson) as ParsedPageLogs | null;
      setParsed(obj && Array.isArray(obj.pages) && obj.pages.length > 0 ? obj : null);
    } catch {
      setParsed(null);
    }
  };

  return (
    <details
      onToggle={handleToggle}
      style={{ marginTop: 3, fontSize: 11.5, maxWidth: 320, overflowWrap: 'anywhere', whiteSpace: 'normal' }}
    >
      <summary style={{ cursor: 'pointer', color: 'var(--text-muted)' }}>
        {parsed?.truncated
          ? `Truncated (${parsed.total_returned ?? 0}${parsed.total_available != null ? `/${parsed.total_available}` : ''}) · ${parsed.pages_fetched ?? parsed.pages?.length ?? 0}p`
          : parsed
            ? `${parsed.pages_fetched ?? parsed.pages?.length ?? 0} page(s) (${parsed.stop_reason || 'exhausted'})`
            : 'Page logs'}
      </summary>
      {parsed && parsed.pages && (
        <div
          style={{
            marginTop: 4,
            paddingLeft: 8,
            borderLeft: '2px solid var(--border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 2,
            maxWidth: 320,
            overflowWrap: 'anywhere',
            whiteSpace: 'normal',
          }}
        >
          {parsed.pages.map((p, idx) => (
            <div
              key={`${p.label || 'p'}-${p.page}-${idx}`}
              className="muted"
              style={{ fontFamily: 'var(--mono-font)', fontSize: 'var(--text-xs)', overflowWrap: 'anywhere', whiteSpace: 'normal' }}
            >
              {p.label ? `[${p.label}] ` : ''}p{p.page} (off={p.offset}): got {p.returned}
              {p.matched != null ? `, match ${p.matched}` : ''}
              {p.total_available != null ? ` / ${p.total_available}` : ''}
              {p.note ? ` · ${p.note}` : ''}
            </div>
          ))}
        </div>
      )}
    </details>
  );
}

interface SyncHealthTabProps {
  sourcing: SourcingStatus | null;
  syncRuns: SyncRunItem[];
  syncRunsHasMore: boolean;
  syncRunsLoadingMore: boolean;
  onLoadMore: () => void;
  odRunning: boolean;
  purgeRunning: boolean;
  reclassifyRunning: boolean;
  onPurgeMismatches: () => void;
  onReclassify: () => void;
  onReloadSourcing: () => Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}

export function SyncHealthTab({
  sourcing,
  syncRuns,
  syncRunsHasMore,
  syncRunsLoadingMore,
  onLoadMore,
  odRunning,
  purgeRunning,
  reclassifyRunning,
  onPurgeMismatches,
  onReclassify,
  onReloadSourcing,
  notify,
}: SyncHealthTabProps) {
  const compactTh: React.CSSProperties = { padding: '8px 10px', fontSize: 'var(--text-xs)' };
  const compactTd: React.CSSProperties = { padding: '8px 10px', fontSize: 12 };

  return (
    <>
      <div className="grid-2">
        <div className="card">
          <h3 className="card-title" style={{ flexWrap: 'wrap', gap: 8 }}>
            <span>Product vs Service Breakdown</span>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-sm"
                onClick={async () => {
                  try {
                    const data = await api.exportBackupJson();
                    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.href = url;
                    a.download = `job_applier_backup_${new Date().toISOString().slice(0, 10)}.json`;
                    a.click();
                    URL.revokeObjectURL(url);
                    notify('Exported portable Vault & Pipeline JSON backup.');
                  } catch (err) {
                    notify(err instanceof Error ? err.message : 'Backup export failed', true);
                  }
                }}
              >
                Export Backup JSON
              </button>
              <InlineConfirm
                label={purgeRunning ? 'Purging…' : 'Purge AI Mismatches'}
                confirmLabel="Purge"
                cancelLabel="Cancel"
                variant="warning"
                size="sm"
                disabled={odRunning}
                ariaLabel="Purge untouched AI mismatch jobs"
                title="Delete untouched discovered jobs flagged as AI Mismatch (Go Track roles are kept)"
                onConfirm={onPurgeMismatches}
              />
              <button
                type="button"
                className="btn btn-sm"
                disabled={odRunning}
                onClick={onReclassify}
              >
                {reclassifyRunning ? 'Reclassifying…' : 'Reclassify All'}
              </button>
            </div>
          </h3>
          <div className="chip-list">
            {Object.entries(sourcing?.company_type_counts || {}).map(([ct, cnt]) => (
              <span key={ct} className={`chip ${ct === 'product' ? 'good' : ct.startsWith('service') ? 'miss' : ''}`}>
                {ct}: <strong>{cnt}</strong>
              </span>
            ))}
            <span className="chip">Closed/inactive: <strong>{sourcing?.inactive_jobs ?? 0}</strong></span>
          </div>
        </div>

        <div className="card">
          <h3 className="card-title">Active Rate-Limit Cooldowns (429/403 Circuit Breaker)</h3>
          {(sourcing?.active_cooldowns || []).length === 0 ? (
            <div className="muted">No domains currently in cooldown.</div>
          ) : (
            sourcing!.active_cooldowns.map((cd) => (
              <div key={cd.domain} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                <span className="muted">
                  <strong>{cd.domain}</strong> ({cd.reason}) until {new Date(cd.cooldown_until).toLocaleString()}
                </span>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={async () => {
                    try {
                      await api.clearCooldown(cd.domain);
                      notify(`Cleared cooldown for ${cd.domain}.`);
                      await onReloadSourcing();
                    } catch (err) {
                      notify(err instanceof Error ? err.message : 'Failed to clear cooldown', true);
                    }
                  }}
                >
                  Clear
                </button>
              </div>
            ))
          )}
        </div>
      </div>

      <div className="table-wrap" style={{ overflowX: 'auto' }}>
        <table>
          <thead>
            <tr>
              <th scope="col" style={compactTh}>Time</th>
              <th scope="col" style={compactTh}>Source</th>
              <th scope="col" style={{ ...compactTh, maxWidth: 320 }}>Target</th>
              <th scope="col" style={compactTh}>Status</th>
              <th scope="col" style={compactTh}>Fetched</th>
              <th scope="col" style={compactTh} title="+Added / Merged">Added / Mrg</th>
              <th scope="col" style={compactTh} title="Filtered / Closed">Filt / Cls</th>
              <th scope="col" style={{ ...compactTh, whiteSpace: 'nowrap' }}>Latency</th>
            </tr>
          </thead>
          <tbody>
            {syncRuns.length === 0 ? (
              <tr>
                <td colSpan={8} className="empty-state">No sync runs logged yet. Sync a company or run a query to populate.</td>
              </tr>
            ) : (
              syncRuns.map((run) => (
                <tr key={run.id}>
                  <td
                    className="muted tabular"
                    style={{ ...compactTd, whiteSpace: 'nowrap' }}
                    title={new Date(run.started_at).toLocaleString()}
                  >
                    {new Date(run.started_at).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}
                  </td>
                  <td style={{ ...compactTd, maxWidth: 160, overflowWrap: 'anywhere' }}>
                    <code>{run.source_name}</code>
                  </td>
                  <td style={{ ...compactTd, maxWidth: 320, overflowWrap: 'anywhere', whiteSpace: 'normal' }}>
                    <div>{run.company_name || '—'}</div>
                    <PageLogsDetails rawJson={run.page_logs_json} />
                    {run.error && (
                      <div style={{ color: 'var(--danger)', fontSize: 11.5, overflowWrap: 'anywhere' }}>{run.error}</div>
                    )}
                  </td>
                  <td style={{ ...compactTd, whiteSpace: 'nowrap' }}>
                    <span
                      className="badge"
                      style={
                        run.status === 'ok'
                          ? { background: 'var(--success-soft)', color: 'var(--success)' }
                          : { background: 'var(--danger-soft)', color: 'var(--danger)' }
                      }
                    >
                      {run.status}
                    </span>
                  </td>
                  <td className="tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>{run.fetched}</td>
                  <td className="tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>
                    <strong>+{run.added}</strong> / {run.merged}
                  </td>
                  <td className="muted tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>
                    {run.filtered} / {run.expired}
                  </td>
                  <td className="muted tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>{run.duration_ms} ms</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {syncRunsHasMore && (
        <div style={{ display: 'flex', justifyContent: 'center', marginTop: 10 }}>
          <button type="button" className="btn btn-sm" onClick={onLoadMore} disabled={syncRunsLoadingMore}>
            {syncRunsLoadingMore ? 'Loading…' : `Load more (showing ${syncRuns.length})`}
          </button>
        </div>
      )}
    </>
  );
}
