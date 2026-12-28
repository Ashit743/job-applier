import { useMemo, useState } from 'react';
import { RefreshCw, Sparkles, Trash2 } from 'lucide-react';
import { useSync } from '../../context/SyncContext';
import type { Company, SavedQueryItem, SyncStepLog } from '../../types';
import { SyncLogPanel } from './SyncLogPanel';

export function isErrorLog(l: SyncStepLog): boolean {
  return l.status === 'error';
}

export function isCooldownOrSkipLog(l: SyncStepLog): boolean {
  return l.status === 'cooldown' || l.status === 'skipped';
}

interface OnDemandSyncCardProps {
  companies: Company[];
  enterprisePortalCount: number | null;
  queries: SavedQueryItem[];
  geminiInfo: {
    configured: boolean;
    model: string;
    unverified_eligible_count?: number;
    rpm_cap?: number;
  } | null;
}

export function OnDemandSyncCard({
  companies,
  enterprisePortalCount,
  queries,
  geminiInfo,
}: OnDemandSyncCardProps) {
  const sync = useSync();
  const [showSyncLog, setShowSyncLog] = useState(false);

  const odTask = sync.task;
  const odRunning = sync.running;
  const odSummary = sync.summary;
  const odPruneSummary = sync.pruneSummary;
  const odPhase = sync.phase;
  const odDoneCount = sync.doneCount;
  const odTotalCount = sync.totalCount;
  const odCurrentLabel = sync.currentLabel;
  const odStepLogs = sync.stepLogs;
  const odIncludeAts = sync.options.includeAts;
  const odIncludeEnterprise = sync.options.includeEnterprise;
  const odIncludeEnrich = sync.options.includeEnrich;
  const odIncludeQueries = sync.options.includeQueries;
  const odIncludeAi = sync.options.includeAi;
  const odAiLimit = sync.options.aiLimit;
  const odPruneStale = sync.options.pruneStale;
  const odMaxAgeDays = sync.options.maxAgeDays;
  const enrichBusy = sync.runningKind === 'enrich_thin';
  const pruneBusy = sync.runningKind === 'prune';

  const atsBoardCount = useMemo(
    () => companies.filter((c) => c.supports_public_sync && c.board_slug).length,
    [companies],
  );
  const weeklyBoardCount = useMemo(
    () =>
      companies.filter(
        (c) => c.supports_public_sync && c.board_slug && (c.sync_cadence || 'daily') === 'weekly',
      ).length,
    [companies],
  );
  const enabledQueryCount = useMemo(() => queries.filter((q) => q.enabled).length, [queries]);
  const paidApiCount = odIncludeQueries ? enabledQueryCount : 0;

  const logStats = useMemo(() => {
    let errors = 0;
    let cooldownSkipped = 0;
    let fetched = 0;
    let added = 0;
    let merged = 0;
    let filtered = 0;
    let aiOk = 0;
    let kafkaBoards = 0;
    const doneStages = new Set<string>();

    for (const l of odStepLogs) {
      doneStages.add(l.stage);
      if (l.stage === 'kafka_ingest') {
        kafkaBoards += 1;
        continue;
      }
      if (isErrorLog(l)) errors += 1;
      else if (isCooldownOrSkipLog(l)) cooldownSkipped += 1;
      if (l.stage.startsWith('fetch_')) fetched += l.fetched;
      added += l.added;
      merged += l.merged;
      filtered += l.filtered_out;
      if (l.stage === 'ai_verify' && l.status === 'ok') aiOk += 1;
    }

    const ks = odTask.kafka_stats;
    if (ks) {
      kafkaBoards = ks.boards;
      fetched += ks.fetched;
      added += ks.added;
      merged += ks.merged;
      filtered += ks.filtered_out;
      errors += ks.errors;
    }

    return {
      errors: odSummary ? odSummary.errors.length : errors,
      cooldownSkipped,
      fetched: odSummary && kafkaBoards === 0 ? odSummary.fetched : fetched,
      added: odSummary && kafkaBoards === 0 ? odSummary.added : added,
      merged: odSummary && kafkaBoards === 0 ? odSummary.merged : merged,
      filtered: odSummary && kafkaBoards === 0 ? odSummary.filtered_out : filtered,
      aiOk: odSummary ? (odSummary.ai_verified ?? aiOk) : aiOk,
      kafkaBoards,
      doneStages,
    };
  }, [odStepLogs, odTask.kafka_stats, odSummary]);

  const stageInfo = useMemo(() => {
    const curLow = `${odPhase} ${odCurrentLabel}`.toLowerCase();
    const ds = logStats.doneStages;
    const list = [
      {
        label: 'Fetching boards',
        done: ds.has('fetch_parallel') || ds.has('fetch_ats') || ds.has('fetch_enterprise') || ds.has('fetch_queries'),
        active: odRunning && (curLow.includes('parallel fetch') || curLow.includes('sync.requested') || curLow.includes('fetch')),
      },
      {
        label: 'Gmail & alerts',
        done: ds.has('resolve_alerts'),
        active: odRunning && (curLow.includes('gmail') || curLow.includes('resolve alert')),
      },
      {
        label: 'Enriching JDs',
        done: ds.has('enrich'),
        active: odRunning && curLow.includes('enrich'),
      },
      {
        label: 'Filtering roles',
        done: ds.has('code_filter'),
        active: odRunning && curLow.includes('code filter'),
      },
      {
        label: 'Pruning & audit',
        done: ds.has('prune') && (ds.has('registry_audit') || !odRunning),
        active: odRunning && (curLow.includes('prune') || curLow.includes('flywheel') || curLow.includes('registry')),
      },
      {
        label: 'AI verification',
        done: ds.has('ai_verify'),
        active: odRunning && curLow.includes('gemini'),
      },
    ];
    let currentIdx = list.findIndex((s) => s.active);
    if (currentIdx < 0) {
      const firstNotDone = list.findIndex((s) => !s.done);
      currentIdx = firstNotDone >= 0 ? firstNotDone : list.length - 1;
    }
    return { list, currentNumber: currentIdx + 1, currentLabel: list[currentIdx].label };
  }, [logStats.doneStages, odPhase, odCurrentLabel, odRunning]);

  const syncOptTags = [
    odIncludeAts ? 'ATS' : '',
    odIncludeAts && sync.options.includeWeeklyBoards ? 'Weekly' : '',
    odIncludeEnterprise ? 'Portals' : '',
    odIncludeEnrich ? 'Enrich' : '',
    odIncludeQueries ? 'Search APIs ON' : 'Free Direct',
    sync.options.includeGmail ? 'Gmail' : '',
    odPruneStale ? `Prune >${odMaxAgeDays}d` : '',
    odIncludeAi && geminiInfo?.configured ? `AI max ${odAiLimit}` : '',
  ]
    .filter(Boolean)
    .join(' · ');

  const hasRunState = odRunning || odStepLogs.length > 0 || odTask.status !== 'idle' || odPruneSummary || odSummary;
  const pct =
    odTotalCount > 0 ? Math.min(100, Math.round((odDoneCount / odTotalCount) * 100)) : odRunning ? 8 : 100;
  const deletedCount = odPruneSummary?.deleted_total ?? odSummary?.deleted_total ?? 0;
  const hasPartialIssues = !odRunning && odTask.status === 'completed' && (logStats.errors > 0 || logStats.cooldownSkipped > 0);
  const barColor =
    odTask.status === 'failed'
      ? 'var(--danger)'
      : hasPartialIssues
        ? 'var(--warning)'
        : !odRunning
          ? 'var(--success)'
          : 'var(--primary)';

  const idleSubtitle = [
    'Manual only',
    `${atsBoardCount} ATS`,
    enterprisePortalCount !== null ? `${enterprisePortalCount} enterprise portals` : null,
    `${paidApiCount} paid API${paidApiCount === 1 ? '' : 's'}`,
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <div className="card" style={{ padding: '14px 18px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: 15 }}>On-Demand Sync</div>
          <div className="muted tabular" style={{ fontSize: 12.5 }}>{idleSubtitle}</div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {odRunning && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void sync.cancelSync()}
              style={{ color: 'var(--danger)' }}
            >
              Stop
            </button>
          )}
          <button
            type="button"
            className="btn btn-sm"
            aria-pressed={!odIncludeQueries}
            onClick={() => sync.setIncludeQueries(!odIncludeQueries)}
            disabled={odRunning}
            style={
              !odIncludeQueries
                ? {
                    background: 'var(--success-soft)',
                    color: 'var(--success)',
                    borderColor: 'var(--success)',
                    fontWeight: 600,
                  }
                : undefined
            }
            title={
              !odIncludeQueries
                ? 'ON: 100% free direct official sources (Search APIs OFF). Click to enable metered APIs.'
                : 'OFF: Search APIs are enabled. Click to return to Free Direct Mode.'
            }
          >
            {!odIncludeQueries ? '✓ Free Direct Mode: ON' : 'Free Direct Mode: OFF'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void sync.startEnrichThin(25, 1000)}
            disabled={odRunning || enrichBusy}
            title="Fetch full real JDs for thin Amazon, Phenom, Eightfold, and JSON-LD links"
          >
            <Sparkles size={13} aria-hidden="true" /> {enrichBusy ? 'Enriching…' : 'Enrich Thin JDs'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void sync.startResolveAlerts(25, 12)}
            disabled={odRunning}
            title="Filter service companies first, probe public ATS boards for GCC/Product alerts, and upgrade thin alert stubs"
          >
            Resolve Alerts
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void sync.startPrune(odMaxAgeDays)}
            disabled={odRunning}
          >
            <Trash2 size={13} aria-hidden="true" /> {pruneBusy ? 'Cleaning…' : 'Clean Old Only'}
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => void sync.startSync(Boolean(geminiInfo?.configured))}
            disabled={odRunning}
          >
            <RefreshCw size={14} className={sync.runningKind === 'on_demand_sync' ? 'spin' : ''} aria-hidden="true" />
            {sync.runningKind === 'on_demand_sync' ? 'Syncing…' : 'On-Demand Sync'}
          </button>
        </div>
      </div>

      {/* Grouped Sync Options (no 1a-3 numbering) */}
      <details style={{ marginTop: 10 }}>
        <summary style={{ cursor: 'pointer', fontSize: 12.5, color: 'var(--text-muted)', fontWeight: 500 }}>
          Sync options ({syncOptTags})
        </summary>
        <div
          className="rd-inset"
          style={{
            marginTop: 10,
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
            gap: 14,
            fontSize: 12.5,
          }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div className="muted" style={{ fontSize: 'var(--text-xs)', fontWeight: 700, letterSpacing: '0.05em', textTransform: 'uppercase' }}>
              Sources
            </div>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={odIncludeAts}
                onChange={(e) => sync.setOptions((o) => ({ ...o, includeAts: e.target.checked }))}
                disabled={odRunning}
              />
              Official ATS boards ({atsBoardCount})
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={Boolean(sync.options.includeWeeklyBoards)}
                onChange={(e) => sync.setOptions((o) => ({ ...o, includeWeeklyBoards: e.target.checked }))}
                disabled={odRunning || !odIncludeAts}
              />
              Include weekly boards ({weeklyBoardCount})
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={odIncludeEnterprise}
                onChange={(e) => sync.setOptions((o) => ({ ...o, includeEnterprise: e.target.checked }))}
                disabled={odRunning}
              />
              Enterprise GCC portals (free)
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={odIncludeEnrich}
                onChange={(e) => sync.setOptions((o) => ({ ...o, includeEnrich: e.target.checked }))}
                disabled={odRunning}
              />
              Auto-enrich thin JDs
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={sync.options.includeGmail}
                onChange={(e) => sync.setOptions((o) => ({ ...o, includeGmail: e.target.checked }))}
                disabled={odRunning}
              />
              Gmail Job Alerts (read-only)
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={odIncludeQueries}
                onChange={(e) => sync.setIncludeQueries(e.target.checked)}
                disabled={odRunning}
              />
              Search APIs ({enabledQueryCount} metered)
            </label>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div className="muted" style={{ fontSize: 'var(--text-xs)', fontWeight: 700, letterSpacing: '0.05em', textTransform: 'uppercase' }}>
              Cleanup
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={odPruneStale}
                  onChange={(e) => sync.setOptions((o) => ({ ...o, pruneStale: e.target.checked }))}
                  disabled={odRunning}
                />
                Remove closed &amp; older than
              </label>
              <select
                value={odMaxAgeDays}
                onChange={(e) => sync.setOptions((o) => ({ ...o, maxAgeDays: Number(e.target.value) }))}
                disabled={odRunning}
                aria-label="Stale job max age in days"
                style={{ minWidth: 68, height: 30 }}
              >
                <option value={7}>7d</option>
                <option value={14}>14d</option>
                <option value={21}>21d</option>
                <option value={30}>30d</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div className="muted" style={{ fontSize: 'var(--text-xs)', fontWeight: 700, letterSpacing: '0.05em', textTransform: 'uppercase' }}>
              AI Verify
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <label
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  cursor: geminiInfo?.configured ? 'pointer' : 'not-allowed',
                  opacity: geminiInfo?.configured ? 1 : 0.6,
                }}
              >
                <input
                  type="checkbox"
                  checked={odIncludeAi && Boolean(geminiInfo?.configured)}
                  onChange={(e) => sync.setOptions((o) => ({ ...o, includeAi: e.target.checked }))}
                  disabled={odRunning || !geminiInfo?.configured}
                />
                Verify new JDs ({geminiInfo?.model || 'no key'})
              </label>
              <select
                value={odAiLimit}
                onChange={(e) => sync.setOptions((o) => ({ ...o, aiLimit: Number(e.target.value) }))}
                disabled={odRunning || !odIncludeAi || !geminiInfo?.configured}
                aria-label="AI verify max jobs per sync"
                style={{ minWidth: 88, height: 30 }}
              >
                <option value={5}>max 5</option>
                <option value={10}>max 10</option>
                <option value={15}>max 15</option>
                <option value={25}>max 25</option>
              </select>
            </div>
          </div>
        </div>
      </details>

      {/* 4-state Sync Status Summary */}
      {hasRunState && (
        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--rd-hairline)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12.5, gap: 10, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0 }}>
              <span
                aria-hidden="true"
                style={{ width: 8, height: 8, borderRadius: 999, background: barColor, flexShrink: 0 }}
              />
              {odRunning ? (
                <span className="tabular">
                  <strong>
                    {odTask.kind === 'on_demand_sync'
                      ? `Stage ${stageInfo.currentNumber} of 6: ${stageInfo.currentLabel}`
                      : odTask.title || 'Running'}
                  </strong>
                  {odTotalCount > 0 && ` (${odDoneCount}/${odTotalCount})`}
                </span>
              ) : odTask.status === 'failed' ? (
                <span style={{ color: 'var(--danger)' }}>
                  <strong>Failed:</strong> {odTask.error || odPhase || 'Unknown error'}
                </span>
              ) : odTask.status === 'cancelled' ? (
                <span className="tabular">
                  <strong>Stopped:</strong> +{logStats.added} new · {logStats.merged} merged
                </span>
              ) : (
                <span className="tabular">
                  <strong>{hasPartialIssues ? 'Completed with issues:' : 'Completed:'}</strong>{' '}
                  <span style={{ color: 'var(--success)', fontWeight: 600 }}>+{logStats.added} new</span>
                  {' · '}
                  <span>{logStats.merged} merged</span>
                  {deletedCount > 0 && (
                    <>
                      {' · '}
                      <span>{deletedCount} removed</span>
                    </>
                  )}
                  {logStats.errors > 0 && (
                    <>
                      {' · '}
                      <span style={{ color: 'var(--danger)', fontWeight: 600 }}>
                        {logStats.errors} error{logStats.errors === 1 ? '' : 's'}
                      </span>
                    </>
                  )}
                  {logStats.cooldownSkipped > 0 && (
                    <>
                      {' · '}
                      <span style={{ color: 'var(--warning)', fontWeight: 600 }}>
                        {logStats.cooldownSkipped} cooldown/skipped
                      </span>
                    </>
                  )}
                </span>
              )}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
              <button
                type="button"
                className="btn btn-sm"
                aria-expanded={showSyncLog}
                onClick={() => setShowSyncLog((v) => !v)}
                style={{ padding: '3px 10px', fontSize: 12, minHeight: 28 }}
              >
                {showSyncLog ? 'Hide Log' : 'View Log'}
              </button>
              {!odRunning && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    void sync.clearLogs();
                    setShowSyncLog(false);
                  }}
                  style={{ padding: '3px 8px', fontSize: 12, minHeight: 28 }}
                >
                  Clear
                </button>
              )}
            </div>
          </div>

          {odRunning && (
            <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div
                role="progressbar"
                aria-label={odTask.title || 'On-demand sync progress'}
                aria-valuenow={pct}
                aria-valuemin={0}
                aria-valuemax={100}
                style={{ width: '100%', height: 6, background: 'var(--surface-alt)', borderRadius: 999, overflow: 'hidden' }}
              >
                <div style={{ width: `${pct}%`, height: '100%', background: barColor, borderRadius: 999, transition: 'width 0.25s ease' }} />
              </div>
              {odTask.kind === 'on_demand_sync' && (
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', fontSize: 'var(--text-xs)' }}>
                  {stageInfo.list.map((st, idx) => (
                    <span
                      key={st.label}
                      style={{
                        padding: '2px 8px',
                        borderRadius: 999,
                        background: st.done ? 'var(--success-soft)' : st.active ? 'var(--primary-soft)' : 'var(--surface-alt)',
                        color: st.done ? 'var(--success)' : st.active ? 'var(--primary-soft-text)' : 'var(--text-muted)',
                        fontWeight: st.active ? 600 : 500,
                      }}
                    >
                      {st.done ? '✓' : st.active ? '●' : '○'} {idx + 1}. {st.label}
                    </span>
                  ))}
                </div>
              )}
              {logStats.kafkaBoards > 0 && (
                <details className="muted" style={{ fontSize: 'var(--text-xs)' }}>
                  <summary style={{ cursor: 'pointer' }}>
                    Engine: Async ({logStats.kafkaBoards} done)
                  </summary>
                  <div style={{ marginTop: 4 }}>
                    Background fetcher consumed {logStats.kafkaBoards} board(s) into SQLite. Filtering waits for all active workers to finish before completing.
                  </div>
                </details>
              )}
            </div>
          )}

          {showSyncLog && (
            <SyncLogPanel
              logs={odStepLogs}
              running={odRunning}
              summary={odSummary}
              pruneSummary={odPruneSummary}
              kafkaBoards={logStats.kafkaBoards}
              stats={{
                fetched: logStats.fetched,
                added: logStats.added,
                merged: logStats.merged,
                filtered: logStats.filtered,
                aiOk: logStats.aiOk,
                errors: logStats.errors,
                cooldownSkipped: logStats.cooldownSkipped,
              }}
              errorsOnly={sync.errorsOnly}
              onErrorsOnlyChange={sync.setErrorsOnly}
            />
          )}
        </div>
      )}
    </div>
  );
}
