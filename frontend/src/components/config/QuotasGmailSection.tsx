import React, { useId, useState } from 'react';
import { Mail, RefreshCw } from 'lucide-react';
import { api } from '../../api';
import { useSync } from '../../context/SyncContext';
import type { AppConfigResponse, GmailOAuthStatus } from '../../types';

function maskEmailAddress(email: string): string {
  const trimmed = (email || '').trim();
  const atIdx = trimmed.indexOf('@');
  if (atIdx <= 0) return trimmed ? '•••' : '';
  return `${trimmed[0]}***@${trimmed.slice(atIdx + 1)}`;
}

const QUOTA_SOURCE_LABEL: Record<string, string> = {
  serpapi_account: 'Live SerpApi /account.json',
  rapidapi_headers: 'RapidAPI headers (SQLite persisted)',
  local_runs_estimate: 'Local SyncRun estimate',
};

interface QuotasGmailSectionProps {
  cfg: AppConfigResponse;
  gmail: GmailOAuthStatus | null;
  gmailError: string | null;
  onGmailUpdated: (next: GmailOAuthStatus) => void;
  onReloadConfig: () => Promise<void>;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function QuotasGmailSection({
  cfg,
  gmail,
  gmailError,
  onGmailUpdated,
  onReloadConfig,
  onRefresh,
  notify,
}: QuotasGmailSectionProps) {
  const idPrefix = useId();
  const sync = useSync();
  const [gmailLabelDraft, setGmailLabelDraft] = useState(gmail?.label || 'JobAlerts');
  const [gmailDaysDraft, setGmailDaysDraft] = useState(gmail?.lookback_days ?? 7);
  const [gmailBusy, setGmailBusy] = useState(false);
  const [showGmailEmail, setShowGmailEmail] = useState(false);
  const [probingJs, setProbingJs] = useState(false);

  const handleSaveGmailSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setGmailBusy(true);
    try {
      const gm = await api.updateGmailSettings({ label: gmailLabelDraft.trim(), lookback_days: gmailDaysDraft });
      onGmailUpdated(gm);
      notify(`Saved Gmail label "${gm.label}" (${gm.lookback_days}d lookback).`);
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save Gmail settings', true);
    } finally {
      setGmailBusy(false);
    }
  };

  const handleProbeJsearch = async () => {
    setProbingJs(true);
    try {
      const res = await api.probeJsearchQuota();
      if (res.quota) {
        notify(`JSearch quota refreshed: ${res.quota.used} / ${res.quota.limit} used (${res.quota.remaining} left).`);
      } else {
        notify(`Probe completed (${res.fetched} roles) but RapidAPI did not return rate-limit headers.`, true);
      }
      await onReloadConfig();
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'JSearch probe failed', true);
    } finally {
      setProbingJs(false);
    }
  };

  const renderQuotaHeader = (title: React.ReactNode, subtitle: string, ok: boolean, badgeText: string) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'nowrap' }}>
      <div style={{ minWidth: 0, flex: 1 }}>
        <h3 className="card-title" style={{ marginBottom: 4, justifyContent: 'flex-start', flexWrap: 'wrap', gap: 6 }}>
          {title}
        </h3>
        <div className="muted" style={{ fontSize: 12.5 }}>{subtitle}</div>
      </div>
      <span
        className="badge"
        style={{
          flexShrink: 0,
          alignSelf: 'flex-start',
          background: ok ? 'var(--success-soft)' : 'var(--warning-soft)',
          color: ok ? 'var(--success)' : 'var(--warning)',
        }}
      >
        {badgeText}
      </span>
    </div>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {gmailError && (
        <div
          className="alert alert-warn"
          role="alert"
          style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}
        >
          <span>{gmailError}</span>
          <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => void onReloadConfig()}>
            <RefreshCw size={13} aria-hidden="true" /> Retry
          </button>
        </div>
      )}

      {gmail && (
        <div className="card">
          {renderQuotaHeader(
            <>
              <Mail size={15} aria-hidden="true" />
              <span>Gmail Job Alerts (Read-Only)</span>
            </>,
            `Zero scraping. Reads only your "${gmail.label}" label via read-only Desktop OAuth and auto-refreshes silently.`,
            gmail.connected,
            gmail.connected ? 'Connected' : 'Not Connected',
          )}

          <form onSubmit={handleSaveGmailSettings} style={{ display: 'flex', gap: 10, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
            <div className="field" style={{ width: 200 }}>
              <label htmlFor={`${idPrefix}-gm-label`}>Gmail Label Filter</label>
              <input id={`${idPrefix}-gm-label`} value={gmailLabelDraft} onChange={(e) => setGmailLabelDraft(e.target.value)} placeholder="JobAlerts" />
            </div>
            <div className="field" style={{ width: 140 }}>
              <label htmlFor={`${idPrefix}-gm-days`}>Lookback (days)</label>
              <input id={`${idPrefix}-gm-days`} type="number" min={1} max={60} value={gmailDaysDraft} onChange={(e) => setGmailDaysDraft(Number(e.target.value) || 7)} />
            </div>
            <button type="submit" className="btn btn-sm" style={{ minHeight: 32 }} disabled={gmailBusy}>Save Filter</button>
            {gmail.connected && (
              <>
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ minHeight: 32 }}
                  disabled={gmailBusy || sync.running}
                  onClick={async () => {
                    setGmailBusy(true);
                    try {
                      const r = await api.backfillIndeedEmails(30);
                      notify(`Indeed backfill (30d): checked ${r.emails_checked} email(s), +${r.added} new, ${r.merged} merged.`);
                      onRefresh();
                      await onReloadConfig();
                    } catch (err) {
                      notify(err instanceof Error ? err.message : 'Indeed backfill failed', true);
                    } finally {
                      setGmailBusy(false);
                    }
                  }}
                >
                  Backfill Indeed (30d)
                </button>
                <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 32 }} disabled={sync.running} onClick={() => void sync.startGmailSync()}>
                  Sync JobAlerts Now
                </button>
              </>
            )}
          </form>

          <div className="muted" style={{ marginTop: 10, fontSize: 12, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            {gmail.connected && gmail.email && (
              <>
                <span>
                  Account: <strong>{showGmailEmail ? gmail.email : maskEmailAddress(gmail.email)}</strong>
                </span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  aria-label={showGmailEmail ? 'Hide connected Gmail address' : 'Reveal connected Gmail address'}
                  aria-pressed={showGmailEmail}
                  onClick={() => setShowGmailEmail((v) => !v)}
                  style={{ minHeight: 28, padding: '0 8px', fontSize: 11.5 }}
                >
                  {showGmailEmail ? 'Hide' : 'Show'}
                </button>
                <span>·</span>
              </>
            )}
            <span className="tabular">Processed messages: <strong>{gmail.processed_count}</strong></span>
            {gmail.last_sync_at ? <span>· Last synced: {new Date(gmail.last_sync_at).toLocaleString()}</span> : null}
            <span>·</span>
            <a href="#/settings/sources" style={{ fontWeight: 500 }}>
              Resolve alerts in Sources &amp; Sync →
            </a>
          </div>
          {gmail.last_error && (
            <div style={{ marginTop: 6, color: 'var(--danger)', fontSize: 12 }}>{gmail.last_error}</div>
          )}
          {!gmail.connected && (
            <details className="rd-inset" style={{ marginTop: 10, fontSize: 12 }}>
              <summary style={{ cursor: 'pointer', fontWeight: 500, color: 'var(--text-muted)' }}>
                First-time setup
              </summary>
              <div className="muted" style={{ marginTop: 6 }}>
                Run <code>python -m app.services.gmail_sync --auth</code> inside <code>backend/</code> once if the token is missing or revoked; auto-refresh resumes automatically afterwards.
              </div>
            </details>
          )}
        </div>
      )}

      {cfg.quotas.aggregators
        .filter((agg, idx, arr) => !agg.provider.startsWith('serpapi_') || idx === arr.findIndex((x) => x.provider.startsWith('serpapi_')))
        .map((agg) => {
          const isSerp = agg.provider.startsWith('serpapi_');
          return (
            <div key={isSerp ? 'serpapi_shared' : agg.provider} className="card">
              {renderQuotaHeader(
                isSerp ? 'SerpApi (shared across Google Jobs & Workday X-Ray)' : agg.label,
                agg.free_quota_note,
                agg.configured,
                agg.configured ? 'Key Configured' : 'Not Configured',
              )}
              <div style={{ marginTop: 10, display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap', fontSize: 13 }}>
                <span className="tabular">
                  Usage: <strong>{agg.monthly_runs_used}</strong> / {agg.monthly_free_limit ?? '—'}
                </span>
                {agg.provider === 'jsearch' && (
                  <>
                    <span className="tabular">
                      Remaining: <strong>{agg.remaining ?? Math.max(0, (agg.monthly_free_limit ?? 200) - agg.monthly_runs_used)}</strong>
                    </span>
                    <span className="muted tabular" style={{ fontSize: 12 }}>
                      Reset in: <strong>{agg.days_until_reset ?? '?'}d</strong> · Next-sync budget:{' '}
                      <strong>{agg.next_sync_budget ?? 0} cr</strong>
                      {agg.surplus_mode ? ' (surplus 2p)' : ' (steady 1p)'}
                    </span>
                  </>
                )}
                <span className="muted" style={{ fontSize: 12 }}>
                  Source: {QUOTA_SOURCE_LABEL[agg.quota_source || 'local_runs_estimate'] || agg.quota_source}
                </span>
                {agg.quota_updated_at && (
                  <span className="muted" style={{ fontSize: 12 }}>
                    Updated: {new Date(agg.quota_updated_at).toLocaleString()}
                  </span>
                )}
                {agg.provider === 'jsearch' && agg.configured && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    style={{ minHeight: 28 }}
                    disabled={probingJs}
                    onClick={() => void handleProbeJsearch()}
                    title="Makes 1 JSearch request to read RapidAPI's real remaining quota headers"
                  >
                    <RefreshCw size={13} className={probingJs ? 'spin' : ''} aria-hidden="true" />
                    {probingJs ? 'Refreshing…' : 'Refresh Quota (1 credit)'}
                  </button>
                )}
              </div>
            </div>
          );
        })}

      <div className="card">
        {renderQuotaHeader(
          'Gemini JD Verifier',
          cfg.quotas.gemini.note,
          cfg.quotas.gemini.configured,
          cfg.quotas.gemini.configured ? cfg.quotas.gemini.model : 'Not Configured',
        )}
      </div>
    </div>
  );
}
