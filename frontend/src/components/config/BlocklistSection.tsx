import React, { useMemo, useState } from 'react';
import { Plus, RotateCcw, X } from 'lucide-react';
import { api } from '../../api';
import type { AppConfigResponse } from '../../types';

type BlocklistRow = {
  name: string;
  source: 'db' | 'override' | 'builtin';
  precedence: 1 | 2 | 3;
};

interface BlocklistSectionProps {
  cfg: AppConfigResponse;
  busy: boolean;
  setBusy: (b: boolean) => void;
  onConfigUpdated: (next: AppConfigResponse) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function BlocklistSection({
  cfg,
  busy,
  setBusy,
  onConfigUpdated,
  onRefresh,
  notify,
}: BlocklistSectionProps) {
  const [newBlocked, setNewBlocked] = useState('');
  const [blockSearch, setBlockSearch] = useState('');
  const [blockScope, setBlockScope] = useState<'all' | 'db' | 'override' | 'builtin'>('all');
  const [unifiedBlockLimit, setUnifiedBlockLimit] = useState(80);
  const [newSignal, setNewSignal] = useState('');

  const q = blockSearch.trim().toLowerCase();
  const unifiedBlockRows = useMemo<BlocklistRow[]>(() => {
    const seen = new Set<string>();
    const out: BlocklistRow[] = [];
    for (const name of cfg.blocklist.user_blocked ?? []) {
      const key = name.trim().toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({ name, source: 'db', precedence: 1 });
    }
    for (const name of cfg.blocklist.unblocked_overrides ?? []) {
      const key = name.trim().toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({ name, source: 'override', precedence: 2 });
    }
    for (const name of cfg.blocklist.builtin_blocked ?? []) {
      const key = name.trim().toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({ name, source: 'builtin', precedence: 3 });
    }
    return out;
  }, [cfg]);

  const filteredBlockRows = useMemo(
    () =>
      unifiedBlockRows.filter((row) => {
        if (blockScope !== 'all' && row.source !== blockScope) return false;
        if (q && !row.name.toLowerCase().includes(q)) return false;
        return true;
      }),
    [unifiedBlockRows, blockScope, q],
  );

  const handleAddBlocked = async (e: React.FormEvent) => {
    e.preventDefault();
    const list = newBlocked.split(',').map((s) => s.trim()).filter(Boolean);
    if (list.length === 0) return;
    setBusy(true);
    try {
      const res = await api.addBlockedCompanies(list);
      onConfigUpdated(res);
      setNewBlocked('');
      notify(
        `Added ${res.added?.length ?? list.length} blocked rule(s). Re-scored ${res.reclassification?.rescored ?? 0} job(s).`,
      );
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add blocked company', true);
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveUserBlocked = async (name: string) => {
    setBusy(true);
    try {
      const res = await api.removeBlockedCompany(name, false);
      onConfigUpdated(res);
      notify(`Removed "${name}" from your DB blocklist and re-scored jobs.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to remove blocked company', true);
    } finally {
      setBusy(false);
    }
  };

  const handleUnblockBuiltin = async (name: string) => {
    setBusy(true);
    try {
      const res = await api.unblockBuiltin(name);
      onConfigUpdated(res);
      notify(`Allowlisted "${name}" (overrides built-in rule) and re-scored jobs.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to allowlist rule', true);
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreBuiltin = async (name: string) => {
    setBusy(true);
    try {
      const res = await api.restoreBuiltin(name);
      onConfigUpdated(res);
      notify(`Re-enabled built-in block for "${name}" and re-scored jobs.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to restore block', true);
    } finally {
      setBusy(false);
    }
  };

  const handleAddSignal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newSignal.trim()) return;
    const next = Array.from(new Set([...cfg.blocklist.custom_service_signals, newSignal.trim().toLowerCase()]));
    setBusy(true);
    try {
      const res = await api.updateConfig({ custom_service_signals: next });
      onConfigUpdated(res);
      setNewSignal('');
      notify(`Added JD service signal and re-scored ${res.reclassification?.rescored ?? 0} job(s).`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add JD signal', true);
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveSignal = async (sig: string) => {
    const next = cfg.blocklist.custom_service_signals.filter((s) => s !== sig);
    setBusy(true);
    try {
      const res = await api.updateConfig({ custom_service_signals: next });
      onConfigUpdated(res);
      notify(`Removed JD signal "${sig}".`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to remove JD signal', true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="card">
        <h3 className="card-title">Add Blocked Company (saves to DB &amp; re-scores jobs)</h3>
        <form onSubmit={handleAddBlocked} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input
            type="text"
            aria-label="Companies to block"
            style={{ flex: 1, minWidth: 240 }}
            placeholder="e.g. Infosys, Acme Consulting (comma-separated allowed)"
            value={newBlocked}
            onChange={(e) => setNewBlocked(e.target.value)}
          />
          <button type="submit" className="btn btn-primary btn-sm" style={{ minHeight: 32 }} disabled={busy || !newBlocked.trim()}>
            <Plus size={14} aria-hidden="true" /> Block &amp; Re-score
          </button>
        </form>
        <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
          Precedence: <strong>1. DB Blocklist</strong> overrides <strong>2. Allowlisted Overrides</strong> overrides <strong>3. Built-in Catalog</strong>.
        </div>
      </div>

      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
          <h3 className="card-title" style={{ margin: 0 }}>
            Unified Company Blocklist ({filteredBlockRows.length} / {unifiedBlockRows.length})
          </h3>
          <input
            type="search"
            aria-label="Search unified company blocklist"
            style={{ width: 240 }}
            placeholder="Search DB, overrides & built-in…"
            value={blockSearch}
            onChange={(e) => {
              setBlockSearch(e.target.value);
              setUnifiedBlockLimit(80);
            }}
          />
        </div>

        <div className="quick-pills" role="group" aria-label="Blocklist source filter" style={{ marginBottom: 12 }}>
          {(
            [
              { id: 'all', label: `All (${unifiedBlockRows.length})` },
              { id: 'db', label: `DB Blocked (${cfg.blocklist.user_blocked.length})` },
              { id: 'override', label: `Allowlisted (${cfg.blocklist.unblocked_overrides.length})` },
              { id: 'builtin', label: `Built-in (${cfg.blocklist.builtin_blocked.length})` },
            ] as const
          ).map((pill) => (
            <button
              key={pill.id}
              type="button"
              className={`pill-btn ${blockScope === pill.id ? 'active' : ''}`}
              aria-pressed={blockScope === pill.id}
              onClick={() => {
                setBlockScope(pill.id);
                setUnifiedBlockLimit(80);
              }}
              style={{ minHeight: 28, padding: '4px 11px', fontSize: 12 }}
            >
              {pill.label}
            </button>
          ))}
        </div>

        {filteredBlockRows.length === 0 ? (
          <div className="muted">No matching entries in the blocklist.</div>
        ) : (
          <div className="rd-inset" style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 420, overflowY: 'auto', padding: 8 }}>
            {filteredBlockRows.slice(0, unifiedBlockLimit).map((row) => {
              const badgeStyle =
                row.source === 'db'
                  ? { background: 'var(--danger-soft)', color: 'var(--danger)', border: '1px solid transparent' }
                  : row.source === 'override'
                    ? { background: 'var(--success-soft)', color: 'var(--success)', border: '1px solid transparent' }
                    : { background: 'var(--surface)', color: 'var(--text-muted)', border: '1px solid var(--rd-hairline-strong)' };
              const badgeLabel =
                row.source === 'db'
                  ? 'DB · Precedence 1'
                  : row.source === 'override'
                    ? 'Allowlisted · Precedence 2'
                    : 'Built-in · Precedence 3';
              return (
                <div
                  key={`${row.source}-${row.name}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 10,
                    padding: '6px 10px',
                    borderRadius: 'var(--radius-sm)',
                    borderBottom: '1px solid var(--rd-hairline)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
                    <span style={{ fontWeight: 500, fontSize: 13 }}>{row.name}</span>
                    <span className="badge" style={{ ...badgeStyle, fontSize: 'var(--text-xs)', padding: '2px 8px' }}>
                      {badgeLabel}
                    </span>
                  </div>
                  <div style={{ flexShrink: 0 }}>
                    {row.source === 'db' && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => void handleRemoveUserBlocked(row.name)}
                        disabled={busy}
                        aria-label={`Remove ${row.name} from DB blocklist`}
                        style={{ minWidth: 28, minHeight: 28, padding: '0 8px', color: 'var(--danger)' }}
                      >
                        <X size={13} aria-hidden="true" /> Remove
                      </button>
                    )}
                    {row.source === 'override' && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void handleRestoreBuiltin(row.name)}
                        disabled={busy}
                        aria-label={`Restore built-in block for ${row.name}`}
                        style={{ minHeight: 28, padding: '0 9px', fontSize: 11.5 }}
                      >
                        <RotateCcw size={12} aria-hidden="true" /> Restore
                      </button>
                    )}
                    {row.source === 'builtin' && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void handleUnblockBuiltin(row.name)}
                        disabled={busy}
                        aria-label={`Allow ${row.name} (override built-in rule)`}
                        style={{ minHeight: 28, padding: '0 9px', fontSize: 11.5 }}
                      >
                        Allow
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {filteredBlockRows.length > unifiedBlockLimit && (
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => setUnifiedBlockLimit((n) => n + 80)}>
              Show {Math.min(80, filteredBlockRows.length - unifiedBlockLimit)} more ({filteredBlockRows.length - unifiedBlockLimit} remaining)
            </button>
            <button type="button" className="btn btn-ghost btn-sm" style={{ minHeight: 28 }} onClick={() => setUnifiedBlockLimit(filteredBlockRows.length)}>
              Show all
            </button>
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">JD Consulting / Staffing Phrases</h3>
        <form onSubmit={handleAddSignal} style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
          <input
            type="text"
            aria-label="Custom JD consulting or staffing phrase"
            style={{ flex: 1, minWidth: 220 }}
            placeholder='Add custom JD phrase, e.g. "bench hiring" or "payroll transfer"'
            value={newSignal}
            onChange={(e) => setNewSignal(e.target.value)}
          />
          <button type="submit" className="btn btn-sm" style={{ minHeight: 32 }} disabled={busy || !newSignal.trim()}>
            <Plus size={14} aria-hidden="true" /> Add Signal
          </button>
        </form>
        {cfg.blocklist.custom_service_signals.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10 }}>
            {cfg.blocklist.custom_service_signals.map((sig) => (
              <span
                key={sig}
                className="badge"
                style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)', display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 4px 2px 10px' }}
              >
                {sig}
                <button
                  type="button"
                  aria-label={`Remove JD signal ${sig}`}
                  onClick={() => void handleRemoveSignal(sig)}
                  style={{ border: 'none', background: 'transparent', color: 'inherit', cursor: 'pointer', minWidth: 28, minHeight: 28, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
                >
                  <X size={12} aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="muted" style={{ fontSize: 12 }}>
          Built-in ({cfg.blocklist.builtin_jd_signals.length}): {cfg.blocklist.builtin_jd_signals.join(' · ')}
        </div>
      </div>
    </div>
  );
}
