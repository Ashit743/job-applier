import { useCallback, useEffect, useState } from 'react';
import { Activity, RefreshCw, Search } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import type { Company, SavedQueryItem, SourcingStatus, SyncRunItem } from '../types';
import { CompanyWatchlistTab } from '../components/sourcing/CompanyWatchlistTab';
import { OnDemandSyncCard } from '../components/sourcing/OnDemandSyncCard';
import { SavedQueriesTab } from '../components/sourcing/SavedQueriesTab';
import { SyncHealthTab } from '../components/sourcing/SyncHealthTab';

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
  const sync = useSync();
  const [sourcing, setSourcing] = useState<SourcingStatus | null>(null);
  const [queries, setQueries] = useState<SavedQueryItem[]>([]);
  const [syncRuns, setSyncRuns] = useState<SyncRunItem[]>([]);
  const [syncRunsHasMore, setSyncRunsHasMore] = useState(true);
  const [syncRunsLoadingMore, setSyncRunsLoadingMore] = useState(false);
  const [sourcingError, setSourcingError] = useState<string | null>(null);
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

  const loadSourcing = useCallback(async () => {
    setSourcingError(null);
    const [stRes, qsRes, runsRes, gmRes] = await Promise.allSettled([
      api.getSourcingStatus(),
      api.listSavedQueries(),
      api.listSyncRuns(40),
      api.getGeminiStatus(),
    ]);
    let failed = 0;
    if (stRes.status === 'fulfilled') setSourcing(stRes.value);
    else failed += 1;
    if (qsRes.status === 'fulfilled') setQueries(qsRes.value);
    else failed += 1;
    if (runsRes.status === 'fulfilled') {
      setSyncRuns(runsRes.value);
      setSyncRunsHasMore(runsRes.value.length >= 40);
    } else {
      failed += 1;
    }
    if (gmRes.status === 'fulfilled') setGeminiInfo(gmRes.value);
    else failed += 1;

    if (failed > 0) {
      setSourcingError(`Failed to load ${failed} sourcing panel${failed === 1 ? '' : 's'}.`);
    }
  }, []);

  useEffect(() => {
    void loadSourcing();
  }, [sync.refreshTick, subTab, loadSourcing]);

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

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {sourcingError && (
        <div
          className="alert alert-warn"
          role="alert"
          style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}
        >
          <span>{sourcingError}</span>
          <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => void loadSourcing()}>
            <RefreshCw size={13} aria-hidden="true" /> Retry
          </button>
        </div>
      )}

      {subTab === 'search' && (
        <OnDemandSyncCard
          companies={companies}
          enterprisePortalCount={typeof sourcing?.enterprise_portal_count === 'number' ? sourcing.enterprise_portal_count : null}
          queries={queries}
          geminiInfo={geminiInfo}
        />
      )}

      {!hideHeaderTabs && (
        <div className="tabs">
          <button type="button" className={`tab-btn ${subTab === 'companies' ? 'active' : ''}`} onClick={() => onSubTabChange('companies')}>
            Target Companies ({companies.length})
          </button>
          <button type="button" className={`tab-btn ${subTab === 'search' ? 'active' : ''}`} onClick={() => onSubTabChange('search')}>
            <Search size={13} style={{ verticalAlign: 'middle', marginRight: 5 }} aria-hidden="true" />
            Job Search APIs
          </button>
          <button type="button" className={`tab-btn ${subTab === 'health' ? 'active' : ''}`} onClick={() => onSubTabChange('health')}>
            <Activity size={13} style={{ verticalAlign: 'middle', marginRight: 5 }} aria-hidden="true" />
            Sync Health &amp; Cooldowns
          </button>
        </div>
      )}

      {subTab === 'companies' && (
        <CompanyWatchlistTab
          companies={companies}
          odRunning={sync.running}
          syncAllRunning={sync.runningKind === 'sync_all'}
          onSyncAll={(fp) => void sync.startSyncAll(fp)}
          onRefresh={onRefresh}
          onReloadSourcing={loadSourcing}
          notify={notify}
        />
      )}

      {subTab === 'search' && (
        <SavedQueriesTab
          sourcing={sourcing}
          queries={queries}
          geminiInfo={geminiInfo}
          odRunning={sync.running}
          runningQueries={sync.runningKind === 'run_queries'}
          onRunQueries={(id) => void sync.startRunQueries(id)}
          onReloadSourcing={loadSourcing}
          notify={notify}
        />
      )}

      {subTab === 'health' && (
        <SyncHealthTab
          sourcing={sourcing}
          syncRuns={syncRuns}
          syncRunsHasMore={syncRunsHasMore}
          syncRunsLoadingMore={syncRunsLoadingMore}
          onLoadMore={() => void handleLoadMoreSyncRuns()}
          odRunning={sync.running}
          purgeRunning={sync.runningKind === 'purge_mismatches'}
          reclassifyRunning={sync.runningKind === 'reclassify'}
          onPurgeMismatches={() => void sync.startPurgeMismatches()}
          onReclassify={() => void sync.startReclassify()}
          onReloadSourcing={loadSourcing}
          notify={notify}
        />
      )}
    </div>
  );
}
