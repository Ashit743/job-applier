import React, { useId, useState } from 'react';
import { Play, Plus, Trash2 } from 'lucide-react';
import { api } from '../../api';
import type { SavedQueryItem, SourcingStatus } from '../../types';
import { formatShortDate } from '../../utils/dates';
import { InlineConfirm } from '../InlineConfirm';

interface SavedQueriesTabProps {
  sourcing: SourcingStatus | null;
  queries: SavedQueryItem[];
  geminiInfo: {
    configured: boolean;
    model: string;
    unverified_eligible_count?: number;
    rpm_cap?: number;
  } | null;
  odRunning: boolean;
  runningQueries: boolean;
  onRunQueries: (queryId?: number) => void;
  onReloadSourcing: () => Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}

export function SavedQueriesTab({
  sourcing,
  queries,
  geminiInfo,
  odRunning,
  runningQueries,
  onRunQueries,
  onReloadSourcing,
  notify,
}: SavedQueriesTabProps) {
  const idPrefix = useId();
  const [qProvider, setQProvider] = useState<'serpapi_gjobs' | 'serpapi_workday' | 'jsearch'>('serpapi_workday');
  const [qText, setQText] = useState('');
  const [qLocation, setQLocation] = useState('Bengaluru, India');
  const [qAge, setQAge] = useState(14);
  const [togglingIds, setTogglingIds] = useState<Set<number>>(() => new Set());

  const handleAddQuery = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!qText.trim()) return;
    try {
      await api.createSavedQuery({
        provider: qProvider,
        query: qText.trim(),
        location: qLocation.trim(),
        max_age_days: qAge,
      });
      setQText('');
      notify('Saved search query added.');
      await onReloadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to create query', true);
    }
  };

  return (
    <>
      <details className="card" style={{ padding: '12px 16px' }}>
        <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600 }}>
          Setup tips (API keys, LinkedIn Alert feed &amp; Gemini verification)
        </summary>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 12, fontSize: 12.5 }}>
          <div className="rd-inset">
            <strong>Wide-Net Aggregators:</strong> Configure optional free API keys in your local <code>backend/.env</code> (status shown in <strong>Settings → Quotas &amp; Gmail</strong>) and restart the backend — keys never leave your machine.
          </div>
          <div className="rd-inset" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong>Zero-Scrape LinkedIn Alert Feed:</strong> Save this Bengaluru search as a daily email alert, then paste it into <strong>Import Alert</strong>.
            </div>
            <button
              type="button"
              className="btn btn-sm"
              style={{ minHeight: 28 }}
              onClick={() => {
                const url =
                  'https://www.linkedin.com/jobs/search/?keywords=(%22SDE%202%22%20OR%20%22SDE%20II%22%20OR%20%22Software%20Development%20Engineer%202%22%20OR%20%22Software%20Engineer%20II%22%20OR%20%22Backend%20Engineer%22%20OR%20%22Full%20Stack%20Developer%22)%20AND%20(%22Node.js%22%20OR%20%22TypeScript%22%20OR%20%22Python%22)&geoId=105214831&f_WT=1%2C3&f_E=3%2C4&f_TPR=r604800';
                navigator.clipboard?.writeText(url);
                notify('Copied cleaned LinkedIn Bengaluru alert URL!');
              }}
            >
              Copy LinkedIn Alert URL
            </button>
          </div>
          <div className="rd-inset" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong>
                Gemini JD Verification (
                {geminiInfo === null
                  ? 'Checking status…'
                  : geminiInfo.configured
                    ? `Active · ${geminiInfo.model}`
                    : 'Key not configured'}
                ):
              </strong>{' '}
              Batch verification runs from <strong>Pipeline</strong> (paced ≤{geminiInfo?.rpm_cap ?? 11} RPM with Stop/Resume).
            </div>
            <span className="badge rd-chip-neutral tabular" style={{ fontSize: 'var(--text-xs)' }}>
              {geminiInfo?.unverified_eligible_count ?? 0} unverified
            </span>
          </div>
        </div>
      </details>

      <div
        style={{
          display: 'flex',
          gap: 10,
          alignItems: 'center',
          flexWrap: 'wrap',
          padding: '10px 14px',
          borderRadius: 'var(--radius)',
          border: '1px solid var(--rd-hairline)',
          background: 'var(--surface)',
        }}
      >
        <strong style={{ fontSize: 12.5 }}>API Quotas:</strong>
        {(sourcing?.aggregators || [])
          .filter((agg, idx, arr) => {
            if (!agg.provider.startsWith('serpapi')) return true;
            return arr.findIndex((x) => x.provider.startsWith('serpapi')) === idx;
          })
          .map((agg) => (
            <span
              key={agg.provider}
              className="badge tabular"
              style={
                agg.configured
                  ? { background: 'var(--success-soft)', color: 'var(--success)' }
                  : { background: 'var(--surface-alt)', color: 'var(--text-muted)' }
              }
              title={agg.free_quota_note}
            >
              {agg.provider.startsWith('serpapi') ? 'SerpApi (shared)' : 'JSearch'}: {agg.monthly_runs_used}
              {agg.monthly_free_limit ? `/${agg.monthly_free_limit}` : ''}
              {!agg.configured ? ' (key missing)' : ''}
            </span>
          ))}
        <span className="muted" style={{ fontSize: 12, marginLeft: 'auto' }}>
          Manage keys &amp; quota refresh in <strong>Settings → Quotas &amp; Gmail</strong>.
        </span>
      </div>

      <form onSubmit={handleAddQuery} className="card" style={{ minWidth: 0 }}>
        <h3 className="card-title">
          <span>Saved Search Queries</span>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-sm"
              title="Disable broad Google Jobs queries and keep only targeted X-Ray queries"
              onClick={async () => {
                try {
                  const res = await api.enableHighRoiPreset();
                  notify(`High-ROI preset applied: ${res.enabled_xray} X-Ray enabled, ${res.disabled_broad} broad queries disabled.`);
                  await onReloadSourcing();
                } catch (err) {
                  notify(err instanceof Error ? err.message : 'Failed to apply High-ROI preset', true);
                }
              }}
            >
              High-ROI X-Ray Only
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => onRunQueries()}
              disabled={odRunning || runningQueries}
            >
              <Play size={13} aria-hidden="true" /> {runningQueries ? 'Running…' : 'Run All Enabled Queries'}
            </button>
          </div>
        </h3>
        <div className="field-grid">
          <div className="field">
            <label htmlFor={`${idPrefix}-q-provider`}>Provider</label>
            <select
              id={`${idPrefix}-q-provider`}
              value={qProvider}
              onChange={(e) => setQProvider(e.target.value as 'serpapi_gjobs' | 'serpapi_workday' | 'jsearch')}
            >
              <option value="serpapi_gjobs">SerpApi Google Jobs</option>
              <option value="serpapi_workday">SerpApi Workday &amp; GCC X-Ray</option>
              <option value="jsearch">JSearch (RapidAPI /search-v2)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-q-text`}>Search Query *</label>
            <input id={`${idPrefix}-q-text`} value={qText} onChange={(e) => setQText(e.target.value)} placeholder="Node.js Fastify Backend" required />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-q-loc`}>Location</label>
            <input id={`${idPrefix}-q-loc`} value={qLocation} onChange={(e) => setQLocation(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-q-age`}>Max Age (days)</label>
            <input id={`${idPrefix}-q-age`} type="number" min={1} max={90} value={qAge} onChange={(e) => setQAge(Number(e.target.value))} />
          </div>
        </div>
        <button type="submit" className="btn btn-sm" style={{ marginTop: 10 }}>
          <Plus size={14} aria-hidden="true" /> Add Query
        </button>
      </form>

      <div className="table-wrap" style={{ minWidth: 0, maxWidth: '100%' }}>
        <table className="rd-saved-queries-table">
          <colgroup>
            <col style={{ width: 64 }} />
            <col style={{ width: 132 }} />
            <col />
            <col style={{ width: 128 }} />
            <col style={{ width: 70 }} />
            <col style={{ width: 92 }} />
            <col style={{ width: 126 }} />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">On</th>
              <th scope="col">Provider</th>
              <th scope="col">Query</th>
              <th scope="col">Location</th>
              <th scope="col">Age</th>
              <th scope="col">Last Run</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {queries.map((q) => (
              <tr key={q.id}>
                <td>
                  <input
                    type="checkbox"
                    checked={q.enabled}
                    disabled={odRunning || runningQueries || togglingIds.has(q.id)}
                    aria-label={`${q.enabled ? 'Disable' : 'Enable'} saved query ${q.query}`}
                    onChange={async () => {
                      if (togglingIds.has(q.id)) return;
                      setTogglingIds((prev) => {
                        const next = new Set(prev);
                        next.add(q.id);
                        return next;
                      });
                      try {
                        await api.updateSavedQuery(q.id, { enabled: !q.enabled });
                        notify(q.enabled ? 'Saved query disabled.' : 'Saved query enabled.');
                        await onReloadSourcing();
                      } catch (err) {
                        notify(err instanceof Error ? err.message : 'Failed to update saved query', true);
                      } finally {
                        setTogglingIds((prev) => {
                          const next = new Set(prev);
                          next.delete(q.id);
                          return next;
                        });
                      }
                    }}
                  />
                </td>
                <td><code>{q.provider}</code></td>
                <td className="rd-saved-queries-query" style={{ fontWeight: 600 }}>{q.query}</td>
                <td className="muted" style={{ overflowWrap: 'anywhere', whiteSpace: 'normal' }}>{q.location}</td>
                <td className="muted tabular">{q.max_age_days}d</td>
                <td className="muted tabular">{formatShortDate(q.last_run_at) || '—'}</td>
                <td>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button type="button" className="btn btn-sm" onClick={() => onRunQueries(q.id)} disabled={odRunning}>
                      <Play size={12} aria-hidden="true" /> {runningQueries ? '…' : 'Run'}
                    </button>
                    <InlineConfirm
                      label={<Trash2 size={14} aria-hidden="true" />}
                      confirmLabel="Delete"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      ariaLabel={`Delete saved query ${q.query}`}
                      title={`Delete saved query "${q.query}"`}
                      onConfirm={async () => {
                        try {
                          await api.deleteSavedQuery(q.id);
                          notify('Saved query deleted.');
                          await onReloadSourcing();
                        } catch (err) {
                          notify(err instanceof Error ? err.message : 'Failed to delete saved query', true);
                        }
                      }}
                    />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
