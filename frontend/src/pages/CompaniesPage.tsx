import React, { useEffect, useId, useState } from 'react';
import {
  Activity,
  Check,
  ExternalLink,
  Globe,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import {
  ATS_TYPES,
  type AtsType,
  type Company,
  type SavedQueryItem,
  type SourcingStatus,
  type SyncResult,
  type SyncRunItem,
} from '../types';
import { AtsBadge } from '../components/StatusBadge';
import { InlineConfirm } from '../components/InlineConfirm';
import { formatShortDate } from '../utils/dates';
import { safeHttpUrl } from '../utils/urls';

function readHashSearchQuery(): string {
  if (typeof window === 'undefined') return '';
  const hash = window.location.hash || '';
  const qIdx = hash.indexOf('?');
  if (qIdx === -1) return '';
  const params = new URLSearchParams(hash.slice(qIdx + 1));
  return (params.get('q') || '').trim();
}

function splitInternalNoteTags(raw: string): { display: string; tags: string[] } {
  if (!raw) return { display: '', tags: [] };
  const tags: string[] = [];
  const cleaned = raw
    .replace(/\[([a-z0-9_.:-]{4,})\]/gi, (match, inner: string) => {
      if (/[_\d]/.test(inner)) {
        tags.push(match);
        return '';
      }
      return match;
    })
    .replace(/^[\s·\-;,]+|[\s·\-;,]+$/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
  return { display: cleaned, tags };
}

interface Props {
  companies: Company[];
  subTab: 'companies' | 'search' | 'health';
  onSubTabChange: (t: 'companies' | 'search' | 'health') => void;
  hideHeaderTabs?: boolean;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function CompaniesPage({
  companies,
  subTab,
  onSubTabChange,
  hideHeaderTabs = false,
  onRefresh,
  notify,
}: Props) {
  const idPrefix = useId();
  const setSubTab = onSubTabChange;

  // Companies form
  const [name, setName] = useState('');
  const [atsType, setAtsType] = useState<AtsType>('greenhouse');
  const [boardSlug, setBoardSlug] = useState('');
  const [careersUrl, setCareersUrl] = useState('');
  const [notes, setNotes] = useState('');
  const [syncingId, setSyncingId] = useState<number | 'all' | null>(null);
  const [filterByProfile, setFilterByProfile] = useState(true);
  const [lastResults, setLastResults] = useState<SyncResult[]>([]);
  const [editingCoId, setEditingCoId] = useState<number | null>(null);
  const [editCoDraft, setEditCoDraft] = useState<Partial<Company>>({});

  const startEditCompany = (c: Company) => {
    setEditingCoId(c.id);
    setEditCoDraft({
      name: c.name,
      ats_type: c.ats_type,
      board_slug: c.board_slug,
      careers_url: c.careers_url,
      notes: c.notes,
    });
  };

  const saveEditCompany = async (id: number) => {
    if (!(editCoDraft.name || '').trim()) {
      notify('Company name is required.', true);
      return;
    }
    try {
      await api.updateCompany(id, {
        name: (editCoDraft.name || '').trim(),
        ats_type: editCoDraft.ats_type,
        board_slug: (editCoDraft.board_slug || '').trim(),
        careers_url: (editCoDraft.careers_url || '').trim(),
        notes: (editCoDraft.notes || '').trim(),
      });
      setEditingCoId(null);
      notify('Company updated.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Update failed', true);
    }
  };

  const toggleCompanyWatchlist = async (c: Company) => {
    try {
      await api.updateCompany(c.id, { is_watchlisted: !c.is_watchlisted });
      notify(`${c.name}: ${!c.is_watchlisted ? 'added to' : 'removed from'} watchlist.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Watchlist update failed', true);
    }
  };

  const toggleCompanyCadence = async (c: Company) => {
    const next: 'daily' | 'weekly' = (c.sync_cadence || 'daily') === 'weekly' ? 'daily' : 'weekly';
    try {
      await api.updateCompany(c.id, { sync_cadence: next });
      notify(`${c.name}: sync cadence set to ${next}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Cadence update failed', true);
    }
  };

  // Persistent server-side background job state lives in SyncContext (survives tab switches & F5 refresh!)
  const sync = useSync();
  const odTask = sync.task;
  const odRunning = sync.running;
  const odSummary = sync.summary;
  const odPruneSummary = sync.pruneSummary;
  const odPhase = sync.phase;
  const odDoneCount = sync.doneCount;
  const odTotalCount = sync.totalCount;
  const odCurrentLabel = sync.currentLabel;
  const odStepLogs = sync.stepLogs;
  const odErrorsOnly = sync.errorsOnly;
  const setOdErrorsOnly = sync.setErrorsOnly;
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

  // Bulk import / add form toggles (keeps Watchlist & ATS uncluttered)
  const [showAddForm, setShowAddForm] = useState(false);
  const [showBulk, setShowBulk] = useState(false);
  const [companySearch, setCompanySearch] = useState<string>(() => readHashSearchQuery());
  const [companyAtsFilter, setCompanyAtsFilter] = useState('');
  const [companyCadenceFilter, setCompanyCadenceFilter] = useState<'' | 'daily' | 'weekly'>('');
  const [companyPage, setCompanyPage] = useState(1);
  const [companyShowAll, setCompanyShowAll] = useState(false);
  const [syncRunsHasMore, setSyncRunsHasMore] = useState(true);
  const [syncRunsLoadingMore, setSyncRunsLoadingMore] = useState(false);
  const [csvText, setCsvText] = useState('name,careers_url,ats_type,board_slug,notes\n');
  const [autoDetectBulk, setAutoDetectBulk] = useState(true);

  useEffect(() => {
    const onHash = () => {
      const nextQ = readHashSearchQuery();
      if (nextQ) {
        setCompanySearch(nextQ);
        setCompanyPage(1);
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // Sourcing v2 state
  const [sourcing, setSourcing] = useState<SourcingStatus | null>(null);
  const [queries, setQueries] = useState<SavedQueryItem[]>([]);
  const [syncRuns, setSyncRuns] = useState<SyncRunItem[]>([]);
  const [showSyncLog, setShowSyncLog] = useState(false);
  const [syncLogFilter, setSyncLogFilter] = useState<'all' | 'errors' | 'changes' | 'stages' | 'kafka'>('all');
  const [syncLogSearch, setSyncLogSearch] = useState('');
  const runningQueryId = sync.runningKind === 'run_queries' ? 'all' : null;

  // New query form
  const [qProvider, setQProvider] = useState<'serpapi_gjobs' | 'serpapi_workday' | 'jsearch'>('serpapi_workday');
  const [qText, setQText] = useState('');
  const [qLocation, setQLocation] = useState('Bengaluru, India');
  const [qAge, setQAge] = useState(14);
  const [geminiInfo, setGeminiInfo] = useState<{
    configured: boolean;
    model: string;
    setup_url: string;
    note: string;
    unverified_eligible_count?: number;
    rpm_cap?: number;
    pacing_secs?: number;
    est_minutes_remaining?: number;
  } | null>(null);

  const loadSourcing = async () => {
    try {
      const [st, qs, runs, gm] = await Promise.all([
        api.getSourcingStatus(),
        api.listSavedQueries(),
        api.listSyncRuns(40),
        api.getGeminiStatus(),
      ]);
      setSourcing(st);
      setQueries(qs);
      setSyncRuns(runs);
      setSyncRunsHasMore(runs.length >= 40);
      setGeminiInfo(gm);
    } catch {
      // ignore if backend temporarily restarting
    }
  };

  const handleLoadMoreSyncRuns = async () => {
    setSyncRunsLoadingMore(true);
    try {
      const more = await api.listSyncRuns(40, syncRuns.length);
      setSyncRuns((prev) => {
        const seen = new Set(prev.map((r) => r.id));
        return [...prev, ...more.filter((r) => !seen.has(r.id))];
      });
      setSyncRunsHasMore(more.length >= 40);
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to load more sync runs', true);
    } finally {
      setSyncRunsLoadingMore(false);
    }
  };

  useEffect(() => {
    loadSourcing();
  }, [sync.refreshTick, subTab]);

  const handleOnDemandSync = async () => {
    await sync.startSync(Boolean(geminiInfo?.configured));
  };

  const handleCancelSync = () => {
    sync.cancelSync();
  };

  const handleEnrichThin = async () => {
    await sync.startEnrichThin(25, 1000);
  };

  const handlePruneOnly = async () => {
    await sync.startPrune(odMaxAgeDays);
  };

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      await api.createCompany({
        name: name.trim(),
        ats_type: atsType,
        board_slug: boardSlug.trim(),
        careers_url: careersUrl.trim(),
        is_watchlisted: true,
        notes: notes.trim(),
      });
      setName('');
      setBoardSlug('');
      setCareersUrl('');
      setNotes('');
      notify('Company added to watchlist.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add company', true);
    }
  };

  const handleSyncOne = async (company: Company) => {
    setSyncingId(company.id);
    try {
      const res = await api.syncCompany(company.id, filterByProfile);
      setLastResults([res]);
      if (res.error) notify(res.error, true);
      else notify(`${res.company_name}: +${res.added} new, ${res.merged} merged, ${res.expired} closed.`);
      onRefresh();
      await loadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Sync failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleSyncAll = async () => {
    await sync.startSyncAll(filterByProfile);
  };

  const handleDiscoverAts = async (c: Company) => {
    setSyncingId(c.id);
    try {
      const res = await api.discoverCompanyAts(c.id);
      notify(res.message, !res.detected);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'ATS detection failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleCrawlJsonld = async (c: Company) => {
    setSyncingId(c.id);
    try {
      const res = await api.crawlCompanyJsonld(c.id);
      setLastResults([res]);
      if (res.error) notify(res.error, true);
      else notify(`JSON-LD crawl (${c.name}): checked ${res.fetched} page(s), +${res.added} new, ${res.merged} merged.`);
      onRefresh();
      await loadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'JSON-LD crawl failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleBulkImport = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await api.bulkImportCompanies(csvText, autoDetectBulk);
      notify(`Imported ${res.added} company(s) (${res.skipped_duplicates} dupes, ${res.ats_detected} ATS auto-detected).`);
      setShowBulk(false);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Bulk import failed', true);
    }
  };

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
      await loadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to create query', true);
    }
  };

  const handleRunQueries = async (queryId?: number) => {
    await sync.startRunQueries(queryId);
  };

  const handleDelete = async (c: Company) => {
    try {
      await api.deleteCompany(c.id);
      notify('Company removed.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Delete failed', true);
    }
  };

  const needsSlug =
    atsType === 'greenhouse' ||
    atsType === 'lever' ||
    atsType === 'ashby' ||
    atsType === 'smartrecruiters' ||
    atsType === 'workable' ||
    atsType === 'recruitee';

  const syncOptTags = [
    odIncludeAts ? 'ATS' : '',
    odIncludeAts && sync.options.includeWeeklyBoards ? 'Weekly' : '',
    odIncludeEnterprise ? 'GCC' : '',
    odIncludeEnrich ? 'Enrich' : '',
    odIncludeQueries ? 'SerpApi/JSearch ON' : 'Free Direct',
    sync.options.includeGmail ? 'Gmail' : '',
    odPruneStale ? `Prune >${odMaxAgeDays}d` : '',
    odIncludeAi && geminiInfo?.configured ? `Gemini max ${odAiLimit}` : '',
  ].filter(Boolean).join(' · ');

  const portalCount = sourcing?.enterprise_portal_count ?? 34;

  const compactTh: React.CSSProperties = { padding: '8px 10px', fontSize: 11 };
  const compactTd: React.CSSProperties = { padding: '8px 10px', fontSize: 12 };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {subTab === 'search' && (
      <div className="card" style={{ padding: '14px 18px' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: 15 }}>On-Demand Sync</div>
            <div className="muted" style={{ fontSize: 12.5 }}>
              Manual only · {companies.filter((c) => c.supports_public_sync && c.board_slug).length} ATS + {portalCount} GCC portals + {queries.filter((q) => q.enabled).length} API queries → Scoring v5 → Gemini Verify (paced ≤11 RPM).
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {odRunning && (
              <button type="button" className="btn btn-sm" onClick={handleCancelSync} style={{ color: 'var(--danger)' }}>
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
                  ? 'ON: 100% free direct official sources (1d. SerpApi/JSearch OFF). Click to enable metered Search APIs.'
                  : 'OFF: 1d. SerpApi/JSearch APIs are enabled. Click to switch back to Free Direct Mode.'
              }
            >
              {!odIncludeQueries ? '✓ Free Direct Mode: ON' : 'Free Direct Mode: OFF'}
            </button>
            <button type="button" className="btn btn-sm" onClick={handleEnrichThin} disabled={odRunning || enrichBusy} title="Fetch full real JDs for thin Amazon, Phenom, Eightfold, and JSON-LD links">
              <Sparkles size={13} /> {enrichBusy ? 'Enriching...' : 'Enrich Thin JDs'}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => sync.startResolveAlerts(25, 12)}
              disabled={odRunning}
              title="Filter service companies first, probe public ATS boards for GCC/Product alerts, and upgrade thin alert stubs to full official JDs"
            >
              Resolve Alerts
            </button>
            <button type="button" className="btn btn-sm" onClick={handlePruneOnly} disabled={odRunning}>
              <Trash2 size={13} /> {pruneBusy ? 'Cleaning...' : 'Clean Old Only'}
            </button>
            <button type="button" className="btn btn-primary btn-sm" onClick={handleOnDemandSync} disabled={odRunning}>
              <RefreshCw size={14} className={sync.runningKind === 'on_demand_sync' ? 'spin' : ''} /> {sync.runningKind === 'on_demand_sync' ? 'Syncing...' : 'On-Demand Sync'}
            </button>
          </div>
        </div>

        <details style={{ marginTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontSize: 12.5, color: 'var(--text-muted)', fontWeight: 500 }}>
            Sync options ({syncOptTags})
          </summary>
          <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap', marginTop: 10, fontSize: 12.5 }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={odIncludeAts} onChange={(e) => sync.setOptions((o) => ({ ...o, includeAts: e.target.checked }))} disabled={odRunning} />
            1a. Official ATS ({companies.filter((c) => c.supports_public_sync && c.board_slug).length})
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }} title="By default weekly boards sync only if untouched ≥7d ago. Check to force-sync all weekly boards now.">
            <input
              type="checkbox"
              checked={Boolean(sync.options.includeWeeklyBoards)}
              onChange={(e) => sync.setOptions((o) => ({ ...o, includeWeeklyBoards: e.target.checked }))}
              disabled={odRunning || !odIncludeAts}
            />
            Include Weekly Boards ({companies.filter((c) => c.supports_public_sync && c.board_slug && (c.sync_cadence || 'daily') === 'weekly').length})
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={odIncludeEnterprise} onChange={(e) => sync.setOptions((o) => ({ ...o, includeEnterprise: e.target.checked }))} disabled={odRunning} />
            1b. Tier-1 &amp; Healthcare GCC (free official APIs)
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={odIncludeEnrich} onChange={(e) => sync.setOptions((o) => ({ ...o, includeEnrich: e.target.checked }))} disabled={odRunning} />
            1c. Auto-Enrich Thin JDs
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={odIncludeQueries} onChange={(e) => sync.setIncludeQueries(e.target.checked)} disabled={odRunning} />
            1d. Search APIs — SerpApi / JSearch ({queries.filter((q) => q.enabled).length} queries · bound to Free Direct Mode)
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={sync.options.includeGmail}
              onChange={(e) => sync.setOptions((o) => ({ ...o, includeGmail: e.target.checked }))}
              disabled={odRunning}
            />
            1e–1f. Gmail JobAlerts (read-only OAuth) + Resolve Alerts → Official ATS
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
            <input type="checkbox" checked={odPruneStale} onChange={(e) => sync.setOptions((o) => ({ ...o, pruneStale: e.target.checked }))} disabled={odRunning} />
            2. Delete closed &amp; &gt;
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
          <label style={{ display: 'flex', alignItems: 'center', gap: 5, cursor: geminiInfo?.configured ? 'pointer' : 'not-allowed', opacity: geminiInfo?.configured ? 1 : 0.6 }}>
            <input
              type="checkbox"
              checked={odIncludeAi && Boolean(geminiInfo?.configured)}
              onChange={(e) => sync.setOptions((o) => ({ ...o, includeAi: e.target.checked }))}
              disabled={odRunning || !geminiInfo?.configured}
            />
            3. AI JD Verify ({geminiInfo?.model || 'no key'})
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
        </details>

        {(odRunning || odStepLogs.length > 0 || odTask.status !== 'idle' || odPruneSummary || odSummary) && (() => {
          const pct = odTotalCount > 0 ? Math.min(100, Math.round((odDoneCount / odTotalCount) * 100)) : (odRunning ? 8 : 100);
          const ks = odTask.kafka_stats;
          const nonKafkaLogs = odStepLogs.filter((l) => l.stage !== 'kafka_ingest');
          const logErrCount = nonKafkaLogs.filter((l) => l.status === 'error' || l.status === 'cooldown').length;
          const kafkaBoards = ks?.boards ?? 0;
          const liveErrCount = odSummary ? odSummary.errors.length : logErrCount + (ks?.errors ?? 0);
          const liveFetched = odSummary ? odSummary.fetched : nonKafkaLogs.reduce((s, l) => s + (l.stage.startsWith('fetch_') ? l.fetched : 0), 0) + (ks?.fetched ?? 0);
          const liveAdded = odSummary ? odSummary.added : nonKafkaLogs.reduce((s, l) => s + l.added, 0) + (ks?.added ?? 0);
          const liveMerged = odSummary ? odSummary.merged : nonKafkaLogs.reduce((s, l) => s + l.merged, 0) + (ks?.merged ?? 0);
          const liveFiltered = odSummary ? odSummary.filtered_out : nonKafkaLogs.reduce((s, l) => s + l.filtered_out, 0) + (ks?.filtered_out ?? 0);
          const liveAi = nonKafkaLogs.filter((l) => l.stage === 'ai_verify' && l.status === 'ok').length;
          const deletedCount = odPruneSummary?.deleted_total ?? odSummary?.deleted_total ?? 0;
          const displayPhase =
            !odRunning && odTask.status === 'completed' && liveErrCount > 0
              ? `Completed with ${liveErrCount} warning/error(s)`
              : odPhase;
          const barColor = odTask.status === 'failed' ? 'var(--danger)' : (liveErrCount > 0 && !odRunning ? 'var(--warning)' : (!odRunning ? 'var(--success)' : 'var(--primary)'));
          const qLower = syncLogSearch.trim().toLowerCase();
          const effFilter = odErrorsOnly ? 'errors' : syncLogFilter;
          const shownLogs = odStepLogs.filter((l) => {
            if (effFilter === 'errors' && l.status === 'ok') return false;
            if (effFilter === 'changes' && l.added === 0 && l.merged === 0 && l.expired === 0) return false;
            if (effFilter === 'stages' && l.stage === 'kafka_ingest') return false;
            if (effFilter === 'kafka' && l.stage !== 'kafka_ingest') return false;
            if (qLower) {
              const hay = `${l.label} ${l.stage} ${l.status} ${l.error || ''} ${l.note || ''}`.toLowerCase();
              if (!hay.includes(qLower)) return false;
            }
            return true;
          });
          const statusPrefix = odRunning
            ? (odTask.title ? `Running ${odTask.title}` : 'Syncing')
            : odTask.status === 'failed'
              ? 'Last Sync Failed'
              : odTask.status === 'cancelled'
                ? 'Last Sync Stopped'
                : 'Last Sync';
          return (
            <div style={{ marginTop: 10, paddingTop: 9, borderTop: '1px solid var(--border)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12.5, gap: 10, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0 }}>
                  <span
                    style={{
                      width: 8,
                      height: 8,
                      borderRadius: 999,
                      background: barColor,
                      flexShrink: 0,
                    }}
                  />
                  <span className="tabular">
                    <strong>{statusPrefix}:</strong>{' '}
                    {odTotalCount > 0 || odDoneCount > 0 ? `Step ${odDoneCount}/${odTotalCount || '?'}` : `${pct}%`}
                    {!odRunning && odTask.status === 'completed' && odTask.kind === 'on_demand_sync' && ' steps'}
                    {displayPhase && (
                      <span className="muted" style={{ fontWeight: 400 }}>
                        {' · '}
                        {displayPhase}
                      </span>
                    )}
                    {kafkaBoards > 0 && (
                      <>
                        {' · '}
                        <span style={{ color: 'var(--primary)' }} title="Boards/portals fetched asynchronously by Go + Kafka and ingested into SQLite">
                          Kafka: <strong>{kafkaBoards}</strong> boards
                        </span>
                      </>
                    )}
                    {' · '}
                    <span style={{ color: 'var(--success)', fontWeight: 600 }}>+{liveAdded} new</span>
                    {' · '}
                    <span style={{ color: liveErrCount > 0 ? 'var(--warning)' : 'var(--text-muted)' }}>
                      {liveErrCount} {liveErrCount === 1 ? 'warning' : 'warnings'}
                    </span>
                    {deletedCount > 0 && (
                      <>
                        {' · '}
                        <span style={{ color: 'var(--danger)' }}>{deletedCount} deleted</span>
                      </>
                    )}
                  </span>
                  {odRunning && odCurrentLabel && (
                    <span className="muted" style={{ fontSize: 12, overflowWrap: 'anywhere' }}>
                      · <code>{odCurrentLabel}</code>
                    </span>
                  )}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-expanded={showSyncLog}
                    onClick={() => setShowSyncLog((v) => !v)}
                    style={{ padding: '3px 10px', fontSize: 12 }}
                  >
                    {showSyncLog ? 'Hide Log' : 'View Log'}
                  </button>
                  {!odRunning && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => { sync.clearLogs(); setShowSyncLog(false); }}
                      style={{ padding: '3px 8px', fontSize: 12 }}
                    >
                      Clear
                    </button>
                  )}
                </div>
              </div>

              {showSyncLog && (
                <div style={{ marginTop: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12, marginBottom: 6, flexWrap: 'wrap', gap: 6 }}>
                    <span>
                      <strong>{odTask.title ? `${odTask.title} · ` : ''}{displayPhase}</strong>
                      {odCurrentLabel && (
                        <span className="muted" style={{ marginLeft: 8 }}>
                          · Calling: <code>{odCurrentLabel}</code>
                        </span>
                      )}
                    </span>
                    <span className="tabular" style={{ fontWeight: 600 }}>
                      {odDoneCount} / {odTotalCount || '?'} ({pct}%)
                    </span>
                  </div>
                  <div style={{ width: '100%', height: 6, background: 'var(--surface-alt)', borderRadius: 999, overflow: 'hidden' }}>
                    <div style={{ width: `${pct}%`, height: '100%', background: barColor, borderRadius: 999, transition: 'width 0.25s ease' }} />
                  </div>
                  {odTask.kind === 'on_demand_sync' && (() => {
                    const doneStages = new Set(odStepLogs.map((x) => x.stage));
                    const curLow = `${odPhase} ${odCurrentLabel}`.toLowerCase();
                    const stages = [
                      { label: '1. Fetch/Enqueue', done: doneStages.has('fetch_parallel') || doneStages.has('fetch_ats') || doneStages.has('fetch_enterprise') || doneStages.has('fetch_queries'), active: odRunning && (curLow.includes('parallel fetch') || curLow.includes('sync.requested')) },
                      { label: '2. Gmail & Alerts', done: doneStages.has('resolve_alerts'), active: odRunning && (curLow.includes('gmail') || curLow.includes('resolve alert')) },
                      { label: '3. JD Enrich', done: doneStages.has('enrich'), active: odRunning && curLow.includes('enrich') },
                      { label: '4. Code Filter', done: doneStages.has('code_filter'), active: odRunning && curLow.includes('code filter') },
                      { label: '5. Prune & Audit', done: doneStages.has('prune') && (doneStages.has('registry_audit') || !odRunning), active: odRunning && (curLow.includes('prune') || curLow.includes('flywheel') || curLow.includes('registry')) },
                      { label: '6. Gemini AI', done: doneStages.has('ai_verify'), active: odRunning && curLow.includes('gemini') },
                    ];
                    return (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 8 }}>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', fontSize: 11 }}>
                          {stages.map((st) => {
                            const bg = st.done ? 'var(--success-soft)' : st.active ? 'var(--primary-soft, rgba(59,130,246,0.16))' : 'var(--surface-alt)';
                            const fg = st.done ? 'var(--success)' : st.active ? 'var(--primary)' : 'var(--text-muted)';
                            const icon = st.done ? '✓' : st.active ? '●' : '○';
                            return (
                              <span
                                key={st.label}
                                style={{
                                  padding: '2px 7px',
                                  borderRadius: 999,
                                  background: bg,
                                  color: fg,
                                  fontWeight: st.active ? 600 : 500,
                                }}
                              >
                                {icon} {st.label}
                              </span>
                            );
                          })}
                        </div>
                        {kafkaBoards > 0 && (
                          <div className="muted" style={{ fontSize: 11 }}>
                            <code>Step {odDoneCount}/{odTotalCount || '?'}</code> tracks every board from Go + Kafka and every Python pipeline stage (1–6 above). Stage 2 (<code>Code Filter</code>) waits until all Kafka boards finish writing to SQLite — so <code>Completed</code> means 100% done!
                          </div>
                        )}
                      </div>
                    );
                  })()}
                  <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 12, marginTop: 8, alignItems: 'center', justifyContent: 'space-between' }}>
                    <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', minWidth: 0 }}>
                      <span>Fetched: <strong>{liveFetched}</strong></span>
                      <span style={{ color: 'var(--success)' }} title="New: First time this role was discovered and added to your database.">
                        +New: <strong>{liveAdded}</strong>
                      </span>
                      <span title="Merged: Matched an existing role (deduplicated) and refreshed its timestamp / attached any better JD or direct ATS link without creating a duplicate.">
                        Merged: <strong>{liveMerged}</strong>
                      </span>
                      <span>Filtered: <strong>{liveFiltered}</strong></span>
                      <span>AI Verified: <strong>{liveAi}</strong></span>
                      {kafkaBoards > 0 && (
                        <span title="Boards/portals consumed asynchronously from Redpanda jobs.raw">
                          Kafka Boards: <strong>{kafkaBoards}</strong>
                        </span>
                      )}
                      <span style={{ color: liveErrCount > 0 ? 'var(--danger)' : 'var(--text-muted)' }}>
                        Errors/Cooldown: <strong>{liveErrCount}</strong>
                      </span>
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8, alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5 }}>
                    <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                      {([
                        ['all', `All (${odStepLogs.length})`],
                        ['errors', `Errors/Warnings (${odStepLogs.filter((x) => x.status !== 'ok').length})`],
                        ['changes', `+New/Merged (${odStepLogs.filter((x) => x.added > 0 || x.merged > 0 || x.expired > 0).length})`],
                        ['stages', 'Pipeline Stages'],
                        ['kafka', `Kafka (${odStepLogs.filter((x) => x.stage === 'kafka_ingest').length})`],
                      ] as const).map(([key, label]) => (
                        <button
                          key={key}
                          type="button"
                          className={`btn btn-sm ${effFilter === key ? 'btn-primary' : 'btn-ghost'}`}
                          style={{ padding: '2px 8px', fontSize: 11 }}
                          onClick={() => {
                            setOdErrorsOnly(key === 'errors');
                            setSyncLogFilter(key);
                          }}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                      <input
                        type="search"
                        value={syncLogSearch}
                        onChange={(e) => setSyncLogSearch(e.target.value)}
                        placeholder="Filter company, portal, error..."
                        style={{ padding: '3px 8px', fontSize: 11.5, minWidth: 190, borderRadius: 6, border: '1px solid var(--border)', background: 'var(--bg)', color: 'var(--text)' }}
                      />
                      <span className="muted tabular">Showing {shownLogs.length}/{odStepLogs.length}</span>
                    </div>
                  </div>
                  <div
                    style={{
                      marginTop: 8,
                      maxHeight: 380,
                      overflowY: 'auto',
                      border: '1px solid var(--border)',
                      borderRadius: 8,
                      background: 'var(--bg)',
                      padding: '6px 10px',
                      fontSize: 12,
                    }}
                  >
                    {shownLogs.length === 0 ? (
                      <div className="muted" style={{ padding: '4px 0' }}>
                        {odRunning ? 'Waiting for matching log entries...' : 'No log entries match this filter.'}
                      </div>
                    ) : (
                      shownLogs.map((l, i) => (
                        <div
                          key={`${l.stage}-${l.label}-${l.index}-${i}`}
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            gap: 8,
                            padding: '4px 0',
                            borderBottom: i === shownLogs.length - 1 ? 'none' : '1px solid var(--border)',
                            alignItems: 'baseline',
                          }}
                        >
                          <div style={{ minWidth: 0, flex: 1, overflowWrap: 'anywhere' }}>
                            <span
                              className="badge"
                              style={{
                                marginRight: 6,
                                fontSize: 10,
                                padding: '1px 5px',
                                background: l.status === 'ok' ? 'var(--success-soft)' : l.status === 'error' ? 'var(--danger-soft)' : 'var(--warning-soft)',
                                color: l.status === 'ok' ? 'var(--success)' : l.status === 'error' ? 'var(--danger)' : 'var(--warning)',
                              }}
                            >
                              {l.status.toUpperCase()}
                            </span>
                            <span className="muted" style={{ fontSize: 10.5, marginRight: 6 }}>[{l.stage}]</span>
                            <strong>{l.label}</strong>
                            {l.error && (
                              <span style={{ color: 'var(--danger)', marginLeft: 6 }}>— {l.error}</span>
                            )}
                            {!l.error && l.note && (
                              <span className="muted" style={{ marginLeft: 6 }}>— {l.note}</span>
                            )}
                            {!l.error && (l.stage.startsWith('fetch_') || l.stage === 'kafka_ingest') && (
                              <span className="muted" style={{ marginLeft: 6 }}>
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
                      ))
                    )}
                  </div>

                  {odPruneSummary && (
                    <div className="muted" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)' }}>
                      Cleanup result: removed <strong>{odPruneSummary.deleted_total}</strong> job(s) (inactive: <strong>{odPruneSummary.deleted_inactive}</strong>, expired: <strong>{odPruneSummary.deleted_expired}</strong>, stale &gt;{odPruneSummary.max_age_days}d agg / &gt;90d live ATS: <strong>{odPruneSummary.deleted_old}</strong>).
                      {odPruneSummary.sample_deleted.length > 0 && (
                        <ul style={{ margin: '6px 0 0 18px', padding: 0, fontSize: 12 }}>
                          {odPruneSummary.sample_deleted.map((row, idx) => <li key={idx}>{row}</li>)}
                        </ul>
                      )}
                    </div>
                  )}

                  {odSummary && (
                    <div className="muted" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)' }}>
                      Summary: {kafkaBoards > 0 ? (
                        <><strong>{kafkaBoards}</strong> Kafka board(s)/portal(s) + </>
                      ) : (
                        <><strong>{odSummary.ats_boards_synced}</strong> ATS + <strong>{odSummary.enterprise_portals_synced || 0}</strong> Tier-1 GCC portals + </>
                      )}
                      <strong>{odSummary.queries_run}</strong> queries ·
                      fetched <strong>{kafkaBoards > 0 ? liveFetched : odSummary.fetched}</strong> ·{' '}
                      <strong style={{ color: 'var(--success)' }} title="First time discovered and added to your database.">
                        +{kafkaBoards > 0 ? liveAdded : odSummary.added} new
                      </strong> ·{' '}
                      <span title="Matched an existing role (deduplicated) and refreshed its timestamp / attached any better JD or direct ATS link without creating a duplicate.">
                        <strong>{kafkaBoards > 0 ? liveMerged : odSummary.merged}</strong> merged
                      </span>{' '}· {kafkaBoards > 0 ? liveFiltered : odSummary.filtered_out} filtered ·{' '}
                      <strong style={{ color: 'var(--danger)' }}>{odSummary.deleted_total} deleted</strong> ·{' '}
                      <strong>{odSummary.ai_verified || 0}</strong> AI-verified ({odSummary.ai_flagged_mismatch || 0} flagged mismatch) ·{' '}
                      <strong style={{ color: liveErrCount > 0 ? 'var(--danger)' : undefined }}>
                        {kafkaBoards > 0 ? liveErrCount : odSummary.errors.length}
                      </strong> error(s).
                      <div style={{ fontSize: 11.5, marginTop: 4 }}>
                        <strong>New</strong> = first time discovered and added · <strong>Merged</strong> = matched an existing role and refreshed/upgraded it without creating a duplicate.
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })()}
      </div>
      )}

      {!hideHeaderTabs && (
        <div className="tabs">
          <button className={`tab-btn ${subTab === 'companies' ? 'active' : ''}`} onClick={() => setSubTab('companies')}>
            Target Companies ({companies.length})
          </button>
          <button className={`tab-btn ${subTab === 'search' ? 'active' : ''}`} onClick={() => { setSubTab('search'); loadSourcing(); }}>
            <Search size={13} style={{ verticalAlign: 'middle', marginRight: 5 }} />
            Job Search APIs (Wide Net)
          </button>
          <button className={`tab-btn ${subTab === 'health' ? 'active' : ''}`} onClick={() => { setSubTab('health'); loadSourcing(); }}>
            <Activity size={13} style={{ verticalAlign: 'middle', marginRight: 5 }} />
            Sync Health &amp; Cooldowns
          </button>
        </div>
      )}

      {subTab === 'companies' && (() => {
        const filteredCompanies = companies.filter((c) => {
          if (companyAtsFilter && c.ats_type !== companyAtsFilter) return false;
          if (companyCadenceFilter && (c.sync_cadence || 'daily') !== companyCadenceFilter) return false;
          if (companySearch.trim()) {
            const q = companySearch.trim().toLowerCase();
            return c.name.toLowerCase().includes(q) || c.board_slug.toLowerCase().includes(q) || c.notes.toLowerCase().includes(q);
          }
          return true;
        });
        const COMPANY_PAGE_SIZE = 50;
        const totalCoPages = Math.max(1, Math.ceil(filteredCompanies.length / COMPANY_PAGE_SIZE));
        const safeCoPage = Math.min(companyPage, totalCoPages);
        const pagedCompanies = companyShowAll
          ? filteredCompanies
          : filteredCompanies.slice((safeCoPage - 1) * COMPANY_PAGE_SIZE, safeCoPage * COMPANY_PAGE_SIZE);
        const dailyCount = companies.filter((c) => (c.sync_cadence || 'daily') === 'daily').length;
        const weeklyCount = companies.filter((c) => (c.sync_cadence || 'daily') === 'weekly').length;
        return (
        <>
          <div className="toolbar" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
            <input
              type="search"
              aria-label="Search target companies"
              style={{ flex: '1 1 130px', minWidth: 130, maxWidth: 240 }}
              placeholder="Search companies…"
              value={companySearch}
              onChange={(e) => { setCompanySearch(e.target.value); setCompanyPage(1); }}
            />
            <select
              value={companyAtsFilter}
              onChange={(e) => { setCompanyAtsFilter(e.target.value); setCompanyPage(1); }}
              aria-label="Filter by ATS platform"
              style={{ width: 'auto', minWidth: 118, padding: '0 24px 0 10px', fontSize: 12 }}
            >
              <option value="">Platforms ({companies.length})</option>
              {ATS_TYPES.filter((a) => companies.some((c) => c.ats_type === a)).map((a) => (
                <option key={a} value={a}>{a} ({companies.filter((c) => c.ats_type === a).length})</option>
              ))}
            </select>
            <select
              value={companyCadenceFilter}
              onChange={(e) => { setCompanyCadenceFilter(e.target.value as '' | 'daily' | 'weekly'); setCompanyPage(1); }}
              aria-label="Filter by sync cadence"
              style={{ width: 'auto', minWidth: 102, padding: '0 24px 0 10px', fontSize: 12 }}
            >
              <option value="">Cadence</option>
              <option value="daily">Daily ({dailyCount})</option>
              <option value="weekly">Weekly ({weeklyCount})</option>
            </select>
            <button type="button" className="btn btn-sm" style={{ padding: '0 10px', fontSize: 12 }} onClick={handleSyncAll} disabled={odRunning || syncingId !== null}>
              <RefreshCw size={13} className={sync.runningKind === 'sync_all' ? 'spin' : ''} /> {sync.runningKind === 'sync_all' ? 'Syncing...' : 'Sync All'}
            </button>
            <button type="button" className="btn btn-sm" style={{ padding: '0 10px', fontSize: 12 }} onClick={() => setShowBulk((v) => !v)}>
              <Upload size={13} /> CSV
            </button>
            <button type="button" className="btn btn-primary btn-sm" style={{ padding: '0 12px', fontSize: 12, whiteSpace: 'nowrap' }} onClick={() => setShowAddForm((v) => !v)}>
              <Plus size={14} /> {showAddForm ? 'Hide Form' : 'Add Company'}
            </button>
          </div>

          {showAddForm && (
          <form onSubmit={handleAdd} className="card">
            <h3 className="card-title">
              <span>Add Target Company</span>
            </h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-co-name`}>Company Name *</label>
                <input id={`${idPrefix}-co-name`} value={name} onChange={(e) => setName(e.target.value)} placeholder="Atlassian" required />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-co-ats`}>ATS / Platform</label>
                <select id={`${idPrefix}-co-ats`} value={atsType} onChange={(e) => setAtsType(e.target.value as AtsType)}>
                  {ATS_TYPES.map((a) => (
                    <option key={a} value={a}>{a}</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-co-slug`}>{needsSlug ? 'Board Slug (for API sync)' : 'Board Slug (optional)'}</label>
                <input
                  id={`${idPrefix}-co-slug`}
                  value={boardSlug}
                  onChange={(e) => setBoardSlug(e.target.value)}
                  placeholder={needsSlug ? 'e.g. stripe, Swiggy, poppulo' : 'Leave blank to auto-detect from URL'}
                />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-co-url`}>Careers URL</label>
                <input id={`${idPrefix}-co-url`} value={careersUrl} onChange={(e) => setCareersUrl(e.target.value)} placeholder="https://company.com/careers" />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 12, alignItems: 'flex-end', marginTop: 12, flexWrap: 'wrap' }}>
              <div className="field" style={{ flex: 1, minWidth: 200 }}>
                <label htmlFor={`${idPrefix}-co-notes`}>Notes</label>
                <input id={`${idPrefix}-co-notes`} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Referral contact, teams of interest..." />
              </div>
              <button type="submit" className="btn btn-primary">
                <Plus size={15} /> Add Company
              </button>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, color: 'var(--text-muted)', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={filterByProfile}
                  onChange={(e) => setFilterByProfile(e.target.checked)}
                />
                Filter by location &amp; eng roles
              </label>
            </div>
          </form>
          )}

          {showBulk && (
            <form onSubmit={handleBulkImport} className="card">
              <h3 className="card-title">Bulk Import Companies (CSV)</h3>
              <div className="field">
                <label htmlFor={`${idPrefix}-csv`}>Columns: name, careers_url, ats_type, board_slug, notes</label>
                <textarea id={`${idPrefix}-csv`} rows={5} value={csvText} onChange={(e) => setCsvText(e.target.value)} />
              </div>
              <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 12.5 }}>
                  <input type="checkbox" checked={autoDetectBulk} onChange={(e) => setAutoDetectBulk(e.target.checked)} />
                  Auto-detect ATS from careers URLs (respects robots.txt)
                </label>
                <button type="submit" className="btn btn-primary btn-sm">Import CSV</button>
              </div>
            </form>
          )}

          {lastResults.length > 0 && (
            <div className="card" style={{ padding: 14 }}>
              <div className="card-title" style={{ marginBottom: 8 }}>Latest Sync Results</div>
              {lastResults.map((r) => (
                <div key={`${r.company_id}-${r.ats_type}`} className="muted" style={{ marginBottom: 4 }}>
                  <strong>{r.company_name}</strong> ({r.ats_type}):{' '}
                  {r.error ? (
                    <span style={{ color: 'var(--danger)' }}>{r.error}</span>
                  ) : (
                    `fetched ${r.fetched}, +${r.added} new, ${r.merged} merged, ${r.filtered_out} filtered, ${r.expired} closed.`
                  )}
                </div>
              ))}
            </div>
          )}

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Company</th>
                  <th>ATS</th>
                  <th>Slug</th>
                  <th style={{ width: 48 }}>Jobs</th>
                  <th style={{ width: 48 }} title="Watchlisted">On</th>
                  <th style={{ width: 82 }}>Synced</th>
                  <th style={{ width: 224, whiteSpace: 'nowrap' }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {pagedCompanies.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="empty-state">No target companies match your filter.</td>
                  </tr>
                ) : (
                  pagedCompanies.map((c) => {
                    const isEditing = editingCoId === c.id;
                    return isEditing ? (
                      <tr key={c.id}>
                        <td>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                            <input
                              value={editCoDraft.name || ''}
                              onChange={(e) => setEditCoDraft((d) => ({ ...d, name: e.target.value }))}
                              placeholder="Company name"
                              aria-label="Edit company name"
                            />
                            <input
                              value={editCoDraft.notes || ''}
                              onChange={(e) => setEditCoDraft((d) => ({ ...d, notes: e.target.value }))}
                              placeholder="Notes"
                              aria-label="Edit company notes"
                            />
                          </div>
                        </td>
                        <td>
                          <select
                            aria-label={`Edit ATS platform for ${c.name}`}
                            value={editCoDraft.ats_type || 'custom'}
                            onChange={(e) => setEditCoDraft((d) => ({ ...d, ats_type: e.target.value as AtsType }))}
                          >
                            {ATS_TYPES.map((a) => (
                              <option key={a} value={a}>{a}</option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                            <input
                              value={editCoDraft.board_slug || ''}
                              onChange={(e) => setEditCoDraft((d) => ({ ...d, board_slug: e.target.value }))}
                              placeholder="Board slug"
                              aria-label="Edit board slug"
                            />
                            <input
                              value={editCoDraft.careers_url || ''}
                              onChange={(e) => setEditCoDraft((d) => ({ ...d, careers_url: e.target.value }))}
                              placeholder="Careers URL"
                              aria-label="Edit careers URL"
                            />
                          </div>
                        </td>
                        <td>{c.job_count}</td>
                        <td>
                          <input
                            type="checkbox"
                            checked={c.is_watchlisted}
                            onChange={() => toggleCompanyWatchlist(c)}
                            aria-label={`Watchlist ${c.name}`}
                          />
                        </td>
                        <td className="muted">{formatShortDate(c.last_synced_at)}</td>
                        <td>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5, flexWrap: 'nowrap' }}>
                            <button type="button" className="btn btn-primary btn-sm" onClick={() => void saveEditCompany(c.id)} title="Save company" aria-label={`Save ${c.name}`} style={{ minHeight: 28, padding: '0 9px' }}>
                              <Check size={13} /> Save
                            </button>
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditingCoId(null)} title="Cancel edit" aria-label={`Cancel editing ${c.name}`} style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}>
                              <X size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ) : (
                    <tr key={c.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{c.name}</div>
                        <div className="muted" style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 2 }}>
                          {c.board_health && (
                            <span
                              className="badge"
                              title={c.last_sync_error || (c.last_http_status ? `HTTP ${c.last_http_status}` : c.board_health)}
                              style={{
                                fontSize: 10,
                                padding: '1px 7px',
                                background:
                                  c.board_health === 'healthy'
                                    ? 'var(--success-soft)'
                                    : ['error', 'cooldown', 'slug_404', 'rate_limited_429', 'blocked_403', 'timeout_error', 'dns_error', 'parse_error'].includes(c.board_health)
                                      ? 'var(--danger-soft)'
                                      : c.board_health === 'ok_zero_blr'
                                        ? 'var(--warning-soft)'
                                        : 'var(--surface-alt)',
                                color:
                                  c.board_health === 'healthy'
                                    ? 'var(--success)'
                                    : ['error', 'cooldown', 'slug_404', 'rate_limited_429', 'blocked_403', 'timeout_error', 'dns_error', 'parse_error'].includes(c.board_health)
                                      ? 'var(--danger)'
                                      : c.board_health === 'ok_zero_blr'
                                        ? 'var(--warning)'
                                        : 'var(--text-muted)',
                              }}
                            >
                              {c.board_health}
                            </span>
                          )}
                          {c.supports_public_sync && c.board_slug && (
                            <button
                              type="button"
                              className="badge"
                              onClick={() => toggleCompanyCadence(c)}
                              title={`Sync cadence: ${c.sync_cadence || 'daily'} — click to toggle Daily / Weekly`}
                              style={{
                                fontSize: 10,
                                padding: '1px 7px',
                                border: '1px solid var(--border)',
                                cursor: 'pointer',
                                background: (c.sync_cadence || 'daily') === 'weekly' ? 'var(--surface-alt)' : 'var(--primary-soft)',
                                color: (c.sync_cadence || 'daily') === 'weekly' ? 'var(--text-muted)' : 'var(--primary-soft-text)',
                                fontWeight: 600,
                              }}
                            >
                              {(c.sync_cadence || 'daily') === 'weekly' ? 'Weekly' : 'Daily'}
                            </button>
                          )}
                          {(c.roles_matched_ever ?? 0) > 0 && <span>Matched: <strong>{c.roles_matched_ever}</strong></span>}
                          {c.notes && (() => {
                            const { display, tags } = splitInternalNoteTags(c.notes);
                            if (!display && tags.length === 0) return null;
                            return (
                              <>
                                {display && (
                                  <span
                                    title={tags.length > 0 ? `${display} (${tags.join(' ')})` : display}
                                    style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', display: 'inline-block' }}
                                  >
                                    {display}
                                  </span>
                                )}
                                {tags.length > 0 && (
                                  <span
                                    className="badge"
                                    title={`Internal tag: ${tags.join(' ')}`}
                                    aria-label={`Internal tag ${tags.join(' ')}`}
                                    style={{
                                      fontSize: 10,
                                      padding: '1px 6px',
                                      background: 'var(--surface-alt)',
                                      color: 'var(--text-subtle)',
                                      border: '1px solid var(--border)',
                                      cursor: 'help',
                                    }}
                                  >
                                    note
                                  </span>
                                )}
                              </>
                            );
                          })()}
                        </div>
                      </td>
                      <td><AtsBadge ats={c.ats_type} /></td>
                      <td>
                        <code
                          title={c.board_slug || ''}
                          style={{ maxWidth: 130, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', display: 'inline-block', verticalAlign: 'middle' }}
                        >
                          {c.board_slug || '—'}
                        </code>
                      </td>
                      <td>{c.job_count}</td>
                      <td>
                        <input
                          type="checkbox"
                          checked={c.is_watchlisted}
                          onChange={() => toggleCompanyWatchlist(c)}
                          aria-label={`Watchlist ${c.name}`}
                        />
                      </td>
                      <td className="muted">{formatShortDate(c.last_synced_at)}</td>
                      <td>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'nowrap', whiteSpace: 'nowrap' }}>
                          {c.supports_public_sync && c.board_slug ? (
                            <>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => void handleSyncOne(c)}
                                disabled={odRunning || syncingId !== null}
                                aria-label={`Sync ${c.name}`}
                                style={{ height: 28, padding: '0 8px', fontSize: 11.5 }}
                              >
                                <RefreshCw size={12} /> {syncingId === c.id ? '...' : 'Sync'}
                              </button>
                              {c.board_health === 'slug_404' && (c.careers_url || c.website) && (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  style={{ color: 'var(--warning)', height: 28, padding: '0 7px', fontSize: 11.5 }}
                                  onClick={() => void handleDiscoverAts(c)}
                                  disabled={odRunning || syncingId !== null}
                                  title="Board returned 404/410 — re-discover migrated ATS slug"
                                  aria-label={`Re-discover ATS slug for ${c.name}`}
                                >
                                  <Sparkles size={12} /> Rediscover
                                </button>
                              )}
                            </>
                          ) : (
                            <>
                              {(c.careers_url || c.website) && (
                                <>
                                  <button
                                    type="button"
                                    className="btn btn-sm"
                                    onClick={() => void handleDiscoverAts(c)}
                                    disabled={odRunning || syncingId !== null}
                                    title="Auto-detect ATS from careers page"
                                    aria-label={`Detect ATS for ${c.name}`}
                                    style={{ height: 28, padding: '0 7px', fontSize: 11.5 }}
                                  >
                                    <Sparkles size={12} /> Detect
                                  </button>
                                  <button
                                    type="button"
                                    className="btn btn-sm"
                                    onClick={() => void handleCrawlJsonld(c)}
                                    disabled={odRunning || syncingId !== null}
                                    title="Polite sitemap + JobPosting JSON-LD crawl"
                                    aria-label={`Crawl JSON-LD for ${c.name}`}
                                    style={{ height: 28, padding: '0 7px', fontSize: 11.5 }}
                                  >
                                    <Globe size={12} /> JSON-LD
                                  </button>
                                </>
                              )}
                            </>
                          )}
                          {(() => {
                            const careersHref = safeHttpUrl(c.careers_url);
                            return careersHref ? (
                              <a
                                href={careersHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn btn-ghost btn-sm"
                                title={`Open ${c.name} careers page`}
                                aria-label={`Open ${c.name} careers page`}
                                style={{ width: 28, height: 28, padding: 0 }}
                              >
                                <ExternalLink size={13} />
                              </a>
                            ) : null;
                          })()}
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            title={`Edit ${c.name}`}
                            aria-label={`Edit ${c.name}`}
                            onClick={() => startEditCompany(c)}
                            style={{ width: 28, height: 28, padding: 0 }}
                          >
                            <Pencil size={13} />
                          </button>
                          <InlineConfirm
                            label={<Trash2 size={13} />}
                            confirmLabel="Remove"
                            cancelLabel="Cancel"
                            variant="ghost"
                            size="sm"
                            ariaLabel={`Remove ${c.name}`}
                            title={`Remove ${c.name}`}
                            onConfirm={() => handleDelete(c)}
                          />
                        </div>
                      </td>
                    </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
          {filteredCompanies.length > COMPANY_PAGE_SIZE && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginTop: 8, fontSize: 12.5 }}>
              <span className="muted tabular">
                {companyShowAll
                  ? `Showing all ${filteredCompanies.length} companies`
                  : `Showing ${(safeCoPage - 1) * COMPANY_PAGE_SIZE + 1}–${Math.min(safeCoPage * COMPANY_PAGE_SIZE, filteredCompanies.length)} of ${filteredCompanies.length} · Page ${safeCoPage} of ${totalCoPages}`}
              </span>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                {!companyShowAll && (
                  <>
                    <button type="button" className="btn btn-sm" disabled={safeCoPage <= 1} onClick={() => setCompanyPage((p) => Math.max(1, p - 1))}>← Prev</button>
                    <button type="button" className="btn btn-sm" disabled={safeCoPage >= totalCoPages} onClick={() => setCompanyPage((p) => Math.min(totalCoPages, p + 1))}>Next →</button>
                  </>
                )}
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setCompanyShowAll((v) => !v)}>
                  {companyShowAll ? `Paginate (${COMPANY_PAGE_SIZE}/page)` : 'Show All'}
                </button>
              </div>
            </div>
          )}
        </>
        );
      })()}

      {subTab === 'search' && (
        <>
          <div className="alert alert-info">
            <strong>Wide-Net Aggregators (Catches Workday, Indeed, LinkedIn, Amazon, Microsoft, Uber, startups):</strong> Configure free API keys in your local <code>backend/.env</code> (status shown in <strong>Settings &rarr; Quotas &amp; Gmail</strong>) and restart the backend — keys never leave your machine and are never echoed to the UI.
          </div>

          <div className="alert alert-info" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong>Zero-Scrape LinkedIn Alert Feed:</strong> Save this cleaned Bengaluru-only search as a daily email alert on LinkedIn (<code>geoId=105214831</code>, On-site/Hybrid, Node/TS/Python) → paste the email into <strong>Import Alert</strong>.
            </div>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                const url = 'https://www.linkedin.com/jobs/search/?keywords=(%22SDE%202%22%20OR%20%22SDE%20II%22%20OR%20%22Software%20Development%20Engineer%202%22%20OR%20%22Software%20Engineer%20II%22%20OR%20%22Backend%20Engineer%22%20OR%20%22Full%20Stack%20Developer%22)%20AND%20(%22Node.js%22%20OR%20%22TypeScript%22%20OR%20%22Python%22)&geoId=105214831&f_WT=1%2C3&f_E=3%2C4&f_TPR=r604800';
                navigator.clipboard?.writeText(url);
                notify('Copied cleaned LinkedIn Bengaluru alert URL!');
              }}
            >
              Copy LinkedIn Alert URL
            </button>
          </div>

          <div className="alert alert-info" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong>Gemini JD Verification ({geminiInfo?.configured ? `Active · ${geminiInfo.model}` : 'GEMINI_API_KEY missing'}):</strong>{' '}
              JD verification lives in <strong>Pipeline</strong> (<code>Verify All</code> · paced ≤{geminiInfo?.rpm_cap ?? 11} RPM with Stop/Continue). Stage 3 inside <strong>On-Demand Sync</strong> above still auto-verifies new arrivals.
            </div>
            <span className="badge" style={{ background: 'var(--surface-alt)', color: 'var(--text-muted)' }}>
              {geminiInfo?.unverified_eligible_count ?? 0} unverified
            </span>
          </div>

          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', padding: '10px 14px', borderRadius: 12, border: '1px solid var(--border)', background: 'var(--surface)' }}>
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

          <form onSubmit={handleAddQuery} className="card">
            <h3 className="card-title">
              <span>Saved Search Queries</span>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  title="Disable broad Google Jobs queries and keep only Workday/Apple/Wayfair/Prime Video/GCC X-Ray queries to stretch SerpApi credits"
                  onClick={async () => {
                    try {
                      const res = await api.enableHighRoiPreset();
                      notify(`High-ROI preset applied: ${res.enabled_xray} X-Ray enabled, ${res.disabled_broad} broad queries disabled.`);
                      await loadSourcing();
                    } catch (err) {
                      notify(err instanceof Error ? err.message : 'Failed to apply High-ROI preset', true);
                    }
                  }}
                >
                  High-ROI X-Ray Only
                </button>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => handleRunQueries()} disabled={odRunning || runningQueryId !== null}>
                  <Play size={13} /> {sync.runningKind === 'run_queries' ? 'Running...' : 'Run All Enabled Queries'}
                </button>
              </div>
            </h3>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-q-provider`}>Provider</label>
                <select id={`${idPrefix}-q-provider`} value={qProvider} onChange={(e) => setQProvider(e.target.value as 'serpapi_gjobs' | 'serpapi_workday' | 'jsearch')}>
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
              <Plus size={14} /> Add Query
            </button>
          </form>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Provider</th>
                  <th>Query</th>
                  <th>Location</th>
                  <th>Max Age</th>
                  <th>Last Run</th>
                  <th style={{ width: 140 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {queries.map((q) => (
                  <tr key={q.id}>
                    <td><code>{q.provider}</code></td>
                    <td style={{ fontWeight: 600 }}>{q.query}</td>
                    <td className="muted">{q.location}</td>
                    <td className="muted">{q.max_age_days}d</td>
                    <td className="muted">{formatShortDate(q.last_run_at)}</td>
                    <td>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button className="btn btn-sm" onClick={() => handleRunQueries(q.id)} disabled={odRunning}>
                          <Play size={12} /> {sync.runningKind === 'run_queries' ? '...' : 'Run'}
                        </button>
                        <InlineConfirm
                          label={<Trash2 size={14} />}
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
                              await loadSourcing();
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
      )}

      {subTab === 'health' && (
        <>
          <div className="grid-2">
            <div className="card">
              <h3 className="card-title" style={{ flexWrap: 'wrap', gap: 8 }}>
                <span>Product vs Service Breakdown</span>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button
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
                    label={sync.runningKind === 'purge_mismatches' ? 'Purging...' : 'Purge AI Mismatches'}
                    confirmLabel="Purge"
                    cancelLabel="Cancel"
                    variant="warning"
                    size="sm"
                    disabled={odRunning}
                    ariaLabel="Purge untouched AI mismatch jobs"
                    title="Delete untouched discovered jobs flagged as AI Mismatch (Go/Golang track roles are kept)"
                    onConfirm={() => { sync.startPurgeMismatches(); }}
                  />
                  <button
                    className="btn btn-sm"
                    disabled={odRunning}
                    onClick={() => sync.startReclassify()}
                  >
                    {sync.runningKind === 'reclassify' ? 'Reclassifying...' : 'Reclassify All'}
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
                      className="btn btn-sm"
                      onClick={async () => {
                        try {
                          await api.clearCooldown(cd.domain);
                          notify(`Cleared cooldown for ${cd.domain}.`);
                          await loadSourcing();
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
                  <th style={compactTh}>Time</th>
                  <th style={compactTh}>Source</th>
                  <th style={{ ...compactTh, maxWidth: 320 }}>Target</th>
                  <th style={compactTh}>Status</th>
                  <th style={compactTh}>Fetched</th>
                  <th style={compactTh} title="+Added / Merged">Added / Mrg</th>
                  <th style={compactTh} title="Filtered / Closed">Filt / Cls</th>
                  <th style={{ ...compactTh, whiteSpace: 'nowrap' }}>Latency</th>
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
                      <td style={{ ...compactTd, maxWidth: 160, overflowWrap: 'anywhere' }}><code>{run.source_name}</code></td>
                      <td style={{ ...compactTd, maxWidth: 320, overflowWrap: 'anywhere', whiteSpace: 'normal' }}>
                        <div>{run.company_name || '—'}</div>
                        {(() => {
                          if (!run.page_logs_json || run.page_logs_json === '{}') return null;
                          try {
                            const pl = JSON.parse(run.page_logs_json) as {
                              pages?: Array<{ page: number; offset: number; returned: number; matched?: number | null; total_available?: number | null; label?: string; note?: string }>;
                              pages_fetched?: number;
                              total_returned?: number;
                              total_available?: number | null;
                              stop_reason?: string;
                              truncated?: boolean;
                            } | null;
                            if (!pl || !Array.isArray(pl.pages) || pl.pages.length === 0) return null;
                            const label = pl.truncated
                              ? `Truncated (${pl.total_returned ?? 0}${pl.total_available != null ? `/${pl.total_available}` : ''}) · ${pl.pages_fetched ?? pl.pages.length}p`
                              : `${pl.pages_fetched ?? pl.pages.length} page(s)`;
                            return (
                              <details style={{ marginTop: 3, fontSize: 11.5, maxWidth: 320, overflowWrap: 'anywhere', whiteSpace: 'normal' }}>
                                <summary
                                  style={{
                                    cursor: 'pointer',
                                    color: pl.truncated ? 'var(--warning)' : 'var(--text-muted)',
                                    fontWeight: pl.truncated ? 600 : 400,
                                  }}
                                >
                                  {label} ({pl.stop_reason || 'exhausted'})
                                </summary>
                                <div style={{ marginTop: 4, paddingLeft: 8, borderLeft: '2px solid var(--border)', display: 'flex', flexDirection: 'column', gap: 2, maxWidth: 320, overflowWrap: 'anywhere', whiteSpace: 'normal' }}>
                                  {pl.pages.map((p, idx) => (
                                    <div key={`${p.label || 'p'}-${p.page}-${idx}`} className="muted" style={{ fontFamily: 'monospace', fontSize: 11, overflowWrap: 'anywhere', whiteSpace: 'normal' }}>
                                      {p.label ? `[${p.label}] ` : ''}p{p.page} (off={p.offset}): got {p.returned}
                                      {p.matched != null ? `, match ${p.matched}` : ''}
                                      {p.total_available != null ? ` / ${p.total_available}` : ''}
                                      {p.note ? ` · ${p.note}` : ''}
                                    </div>
                                  ))}
                                </div>
                              </details>
                            );
                          } catch {
                            return null;
                          }
                        })()}
                        {run.error && <div style={{ color: 'var(--danger)', fontSize: 11.5, overflowWrap: 'anywhere' }}>{run.error}</div>}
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
                      <td className="tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}><strong>+{run.added}</strong> / {run.merged}</td>
                      <td className="muted tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>{run.filtered} / {run.expired}</td>
                      <td className="muted tabular" style={{ ...compactTd, whiteSpace: 'nowrap' }}>{run.duration_ms} ms</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          {syncRunsHasMore && (
            <div style={{ display: 'flex', justifyContent: 'center', marginTop: 10 }}>
              <button type="button" className="btn btn-sm" onClick={handleLoadMoreSyncRuns} disabled={syncRunsLoadingMore}>
                {syncRunsLoadingMore ? 'Loading...' : `Load more (showing ${syncRuns.length})`}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
