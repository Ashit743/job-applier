import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  Briefcase,
  CheckSquare,
  Mail,
  Moon,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Sun,
  Target,
  X,
} from 'lucide-react';
import { api } from './api';
import type {
  AnalyticsData,
  AnswerBankItem,
  Company,
  Contact,
  Job,
  Profile,
  ResumeVariant,
  SourceFacet,
} from './types';
import { AddJobModal } from './components/AddJobModal';
import { AppliedCaptureModal } from './components/AppliedCaptureModal';
import { CommandPalette, type CommandPaletteAction } from './components/CommandPalette';
import { ImportAlertModal } from './components/ImportAlertModal';
import { JobDetailDrawer } from './components/JobDetailDrawer';
import { SyncProvider, useSync } from './context/SyncContext';
import { FocusPage } from './pages/FocusPage';
import { JobsPage, type JobsViewMode, type QuickFilter } from './pages/JobsPage';
import { ApplicationsPage, type ApplicationsTab } from './pages/ApplicationsPage';
import { SettingsPage, type SettingsSection } from './pages/SettingsPage';
import { InsightsPage } from './pages/InsightsPage';
import { PIPELINE_STATUSES, isInPipeline } from './utils/jobFilters';

type Route = 'focus' | 'pipeline' | 'applications' | 'settings' | 'insights';

const PAGE_TITLES: Record<Route, string> = {
  focus: 'Focus',
  pipeline: 'Pipeline',
  applications: 'Applications',
  settings: 'Settings',
  insights: 'Insights',
};

const VALID_SETTINGS_SECTIONS: ReadonlySet<SettingsSection> = new Set([
  'sources',
  'watchlist',
  'profile',
  'rules',
  'blocklist',
  'regex',
  'quotas',
]);

const VALID_APPS_TABS: ReadonlySet<ApplicationsTab> = new Set(['list', 'board', 'contacts']);

function parseHashLocation(): {
  route: Route;
  settingsSection?: SettingsSection;
  appsTab?: ApplicationsTab;
} {
  const raw = window.location.hash.replace(/^#\/?/, '').trim();
  const [head, sub] = raw.split('/').map((s) => (s || '').toLowerCase());

  switch (head) {
    case 'focus':
    case 'dashboard':
    case '':
      return { route: 'focus' };
    case 'pipeline':
    case 'jobs':
      return { route: 'pipeline' };
    case 'applications':
      return {
        route: 'applications',
        appsTab: VALID_APPS_TABS.has(sub as ApplicationsTab) ? (sub as ApplicationsTab) : undefined,
      };
    case 'contacts':
      return { route: 'applications', appsTab: 'contacts' };
    case 'insights':
      return { route: 'insights' };
    case 'companies':
      return {
        route: 'settings',
        settingsSection: sub === 'search' || sub === 'health' || sub === 'sources' ? 'sources' : 'watchlist',
      };
    case 'vault':
      return { route: 'settings', settingsSection: 'profile' };
    case 'config':
      if (sub === 'blocklist' || sub === 'regex' || sub === 'rules' || sub === 'quotas') {
        return { route: 'settings', settingsSection: sub };
      }
      return { route: 'settings', settingsSection: 'rules' };
    case 'settings':
      return {
        route: 'settings',
        settingsSection: VALID_SETTINGS_SECTIONS.has(sub as SettingsSection) ? (sub as SettingsSection) : 'sources',
      };
    default:
      return { route: 'focus' };
  }
}

function buildCanonicalHash(route: Route, settingsSection: SettingsSection, appsTab: ApplicationsTab): string {
  if (route === 'settings') return `#/settings/${settingsSection}`;
  if (route === 'applications' && appsTab !== 'list') return `#/applications/${appsTab}`;
  return `#/${route}`;
}

function SidebarGeminiStatus({ onOpenJobs }: { onOpenJobs: () => void }) {
  const { geminiTask, geminiRunning, clearGeminiLogs } = useSync();
  if (!geminiRunning && geminiTask.status === 'idle') return null;
  const pct =
    geminiTask.total > 0
      ? Math.min(100, Math.round((geminiTask.done / geminiTask.total) * 100))
      : geminiRunning
        ? 8
        : 100;
  const bg = geminiRunning
    ? 'var(--primary-soft)'
    : geminiTask.status === 'failed'
      ? 'var(--danger-soft)'
      : geminiTask.status === 'cancelled'
        ? 'var(--warning-soft)'
        : 'var(--success-soft)';
  const border = geminiRunning
    ? 'var(--primary)'
    : geminiTask.status === 'failed'
      ? 'var(--danger)'
      : geminiTask.status === 'cancelled'
        ? 'var(--warning)'
        : 'var(--success)';
  const color = geminiRunning
    ? 'var(--primary-soft-text)'
    : geminiTask.status === 'failed'
      ? 'var(--danger)'
      : geminiTask.status === 'cancelled'
        ? 'var(--warning)'
        : 'var(--success)';
  return (
    <div style={{ width: '100%', background: bg, border: `1px solid ${border}`, borderRadius: 12, padding: '7px 10px', color, fontSize: 11.5 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, marginBottom: geminiRunning ? 4 : 0 }}>
        <button
          type="button"
          onClick={onOpenJobs}
          style={{
            background: 'transparent',
            border: 'none',
            padding: 0,
            color: 'inherit',
            font: 'inherit',
            fontWeight: 600,
            cursor: 'pointer',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            flex: 1,
            textAlign: 'left',
          }}
        >
          {geminiRunning
            ? 'Gemini AI Verify'
            : geminiTask.status === 'failed'
              ? 'Gemini failed'
              : geminiTask.status === 'cancelled'
                ? 'Gemini paused'
                : 'Gemini verified'}
        </button>
        {geminiTask.total > 0 && <span style={{ flexShrink: 0 }} className="tabular">{geminiTask.done}/{geminiTask.total}</span>}
        {!geminiRunning && (
          <button
            type="button"
            onClick={clearGeminiLogs}
            aria-label="Dismiss Gemini notice"
            style={{ background: 'transparent', border: 'none', padding: 1, color: 'inherit', cursor: 'pointer', display: 'inline-flex', opacity: 0.8 }}
          >
            <X size={13} />
          </button>
        )}
      </div>
      {geminiRunning && (
        <div style={{ height: 4, borderRadius: 999, background: 'var(--border)', overflow: 'hidden' }}>
          <div style={{ width: `${pct}%`, height: '100%', background: 'var(--primary)', transition: 'width 0.25s' }} />
        </div>
      )}
    </div>
  );
}

function SidebarLiveSync({
  onOpenSources,
  lastRefreshAtRef,
  onQuietRefresh,
}: {
  onOpenSources: () => void;
  lastRefreshAtRef: React.MutableRefObject<number>;
  onQuietRefresh: () => void;
}) {
  const { task, running, doneCount, totalCount, phase, currentLabel, pollNow, clearLogs } = useSync();

  useEffect(() => {
    const onFocus = () => {
      pollNow().then((snap) => {
        const isBusy = snap ? snap.status === 'running' : running;
        if (!isBusy && Date.now() - lastRefreshAtRef.current > 20_000) {
          onQuietRefresh();
        }
      });
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [pollNow, running, lastRefreshAtRef, onQuietRefresh]);

  if (!running && task.status === 'idle') return null;

  const pct = totalCount > 0 ? Math.min(100, Math.round((doneCount / totalCount) * 100)) : running ? 12 : 100;
  const bg = running
    ? 'var(--primary-soft)'
    : task.status === 'failed'
      ? 'var(--danger-soft)'
      : task.status === 'cancelled'
        ? 'var(--warning-soft)'
        : 'var(--success-soft)';
  const border = running
    ? 'var(--primary)'
    : task.status === 'failed'
      ? 'var(--danger)'
      : task.status === 'cancelled'
        ? 'var(--warning)'
        : 'var(--success)';
  const color = running
    ? 'var(--primary-soft-text)'
    : task.status === 'failed'
      ? 'var(--danger)'
      : task.status === 'cancelled'
        ? 'var(--warning)'
        : 'var(--success)';
  const barColor = running
    ? 'var(--primary)'
    : task.status === 'failed'
      ? 'var(--danger)'
      : task.status === 'cancelled'
        ? 'var(--warning)'
        : 'var(--success)';

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        background: bg,
        border: `1px solid ${border}`,
        borderRadius: 12,
        padding: '8px 10px',
        color,
        fontSize: 11.5,
      }}
      title={currentLabel || phase || task.title}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontWeight: 600, marginBottom: running ? 4 : 2, gap: 6 }}>
        <button
          type="button"
          onClick={onOpenSources}
          style={{
            background: 'transparent',
            border: 'none',
            padding: 0,
            color: 'inherit',
            font: 'inherit',
            fontWeight: 600,
            cursor: 'pointer',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            textAlign: 'left',
            flex: 1,
          }}
        >
          {running ? task.title || 'Running…' : task.status === 'failed' ? 'Last job failed' : task.status === 'cancelled' ? 'Last job cancelled' : 'Last job done'}
        </button>
        {totalCount > 0 && <span style={{ flexShrink: 0 }} className="tabular">{doneCount}/{totalCount}</span>}
        {!running && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              clearLogs();
            }}
            aria-label="Dismiss last job notice"
            title="Dismiss"
            style={{
              background: 'transparent',
              border: 'none',
              padding: 1,
              color: 'inherit',
              cursor: 'pointer',
              display: 'inline-flex',
              opacity: 0.8,
            }}
          >
            <X size={13} />
          </button>
        )}
      </div>
      {running ? (
        <div style={{ height: 4, borderRadius: 999, background: 'var(--border)', overflow: 'hidden' }}>
          <div style={{ width: `${pct}%`, height: '100%', background: barColor, transition: 'width 0.25s' }} />
        </div>
      ) : (
        <div
          role="button"
          tabIndex={0}
          onClick={onOpenSources}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              onOpenSources();
            }
          }}
          style={{ fontSize: 10.5, opacity: 0.85, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', cursor: 'pointer' }}
        >
          {task.title}: {task.phase}
        </div>
      )}
    </div>
  );
}

export default function App() {
  const initialHash = useMemo(() => parseHashLocation(), []);
  const [route, setRoute] = useState<Route>(initialHash.route);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>(initialHash.settingsSection ?? 'sources');
  const [appsTab, setAppsTab] = useState<ApplicationsTab>(initialHash.appsTab ?? 'list');
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    const onHash = () => {
      const parsed = parseHashLocation();
      setRoute(parsed.route);
      if (parsed.settingsSection) setSettingsSection(parsed.settingsSection);
      if (parsed.appsTab) setAppsTab(parsed.appsTab);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    const desired = buildCanonicalHash(route, settingsSection, appsTab);
    if (window.location.hash !== desired) {
      window.history.replaceState(null, '', desired);
    }
  }, [route, settingsSection, appsTab]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const isMac = useMemo(
    () => typeof navigator !== 'undefined' && /mac/i.test(navigator.platform || navigator.userAgent || ''),
    [],
  );

  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    try {
      const saved = localStorage.getItem('job_applier_theme');
      if (saved === 'dark' || saved === 'light') return saved;
      return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem('job_applier_theme', theme);
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  const [online, setOnline] = useState<boolean>(true);
  const [initialLoading, setInitialLoading] = useState<boolean>(true);
  const [showAddJob, setShowAddJob] = useState(false);
  const [showImportAlert, setShowImportAlert] = useState(false);
  const [openJobId, setOpenJobId] = useState<number | null>(null);
  const [drawerQueueIds, setDrawerQueueIds] = useState<number[]>([]);
  const [appliedJob, setAppliedJob] = useState<Job | null>(null);
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);

  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [allJobs, setAllJobs] = useState<Job[]>([]);
  const [filteredJobs, setFilteredJobs] = useState<Job[] | null>(null);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [enterprisePortalCount, setEnterprisePortalCount] = useState<number | undefined>(undefined);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [resumes, setResumes] = useState<ResumeVariant[]>([]);
  const [answers, setAnswers] = useState<AnswerBankItem[]>([]);
  const [contacts, setContacts] = useState<Contact[]>([]);

  // Persistent Pipeline view/filter state across sidebar tab switches AND F5 reloads
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [atsFilter, setAtsFilter] = useState('');
  const [selectedSources, setSelectedSources] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem('job_applier_sources_filter_v1');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed.map(String).filter(Boolean);
      }
    } catch {
      // ignore storage errors
    }
    return [];
  });
  const [sourceFacets, setSourceFacets] = useState<SourceFacet[]>([]);
  const [sortBy, setSortBy] = useState('acceptability_desc');
  const [selectedPipelineJobId, setSelectedPipelineJobId] = useState<number | null>(null);
  const [jobsView, setJobsView] = useState<JobsViewMode>(() => {
    try {
      return localStorage.getItem('job_applier_jobs_view_v2') === 'table' ? 'table' : 'split';
    } catch {
      return 'split';
    }
  });
  const [jobsQuickFilter, setJobsQuickFilter] = useState<QuickFilter>(() => {
    try {
      const v = localStorage.getItem('job_applier_quick_filter');
      if (v && ['recommended', 'top', 'direct_ats', 'stretch', 'go', 'pipeline', 'all'].includes(v)) {
        return v as QuickFilter;
      }
    } catch {
      // ignore
    }
    return 'recommended';
  });
  const [hideAiMismatch, setHideAiMismatch] = useState<boolean>(true);
  const hideMismatchInitRef = useRef(false);

  const [serpQuota, setSerpQuota] = useState<{ used: number; limit: number; daysUntilReset?: number } | null>(null);
  const [jsearchQuota, setJsearchQuota] = useState<{
    used: number;
    limit: number;
    remaining?: number;
    daysUntilReset?: number;
    nextSyncBudget?: number;
  } | null>(null);
  const [quotaRefreshing, setQuotaRefreshing] = useState(false);
  const lastQuotaTickRef = useRef(0);
  const jobsReqSeqRef = useRef(0);
  const lastRefreshAtRef = useRef(0);

  const hasPipelineApiFilter =
    Boolean(debouncedSearch || statusFilter || atsFilter) ||
    selectedSources.length > 0 ||
    sortBy !== 'acceptability_desc';

  const pipelineJobs = hasPipelineApiFilter && filteredJobs !== null ? filteredJobs : allJobs;

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    try {
      localStorage.setItem('job_applier_jobs_view_v2', jobsView);
    } catch {
      /* ignore */
    }
  }, [jobsView]);

  useEffect(() => {
    try {
      localStorage.setItem('job_applier_quick_filter', jobsQuickFilter);
    } catch {
      /* ignore */
    }
  }, [jobsQuickFilter]);

  useEffect(() => {
    try {
      localStorage.setItem('job_applier_sources_filter_v1', JSON.stringify(selectedSources));
    } catch {
      /* ignore */
    }
  }, [selectedSources]);

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    window.setTimeout(() => {
      setToast((curr) => (curr?.msg === msg ? null : curr));
    }, 3600);
  }, []);

  const refreshPipelineFiltered = useCallback(async () => {
    const seq = ++jobsReqSeqRef.current;
    try {
      const list = await api.listJobs({
        q: debouncedSearch || undefined,
        status: statusFilter || undefined,
        ats_type: atsFilter || undefined,
        sources: selectedSources.length > 0 ? selectedSources : undefined,
        sort: sortBy,
        include_jd: false,
      });
      if (seq === jobsReqSeqRef.current) {
        if (!hasPipelineApiFilter) {
          setAllJobs(list);
          setFilteredJobs(null);
        } else {
          setFilteredJobs(list);
        }
        setOnline(true);
      }
    } catch {
      if (seq === jobsReqSeqRef.current) {
        setOnline(false);
      }
    }
  }, [debouncedSearch, statusFilter, atsFilter, selectedSources, sortBy, hasPipelineApiFilter]);

  const refreshPipelineFilteredRef = useRef(refreshPipelineFiltered);
  refreshPipelineFilteredRef.current = refreshPipelineFiltered;
  const hasPipelineApiFilterRef = useRef(hasPipelineApiFilter);
  hasPipelineApiFilterRef.current = hasPipelineApiFilter;

  const applyQuotas = useCallback((src: Awaited<ReturnType<typeof api.getSourcingStatus>>) => {
    if (typeof src.enterprise_portal_count === 'number') {
      setEnterprisePortalCount(src.enterprise_portal_count);
    }
    const serp = src.aggregators.find((a) => a.provider === 'serpapi_gjobs');
    setSerpQuota(
      serp && serp.monthly_free_limit
        ? { used: serp.monthly_runs_used, limit: serp.monthly_free_limit, daysUntilReset: serp.days_until_reset }
        : null,
    );
    const js = src.aggregators.find((a) => a.provider === 'jsearch');
    setJsearchQuota(
      js && js.configured && js.monthly_free_limit
        ? {
            used: js.monthly_runs_used,
            limit: js.monthly_free_limit,
            remaining: js.remaining,
            daysUntilReset: js.days_until_reset,
            nextSyncBudget: js.next_sync_budget,
          }
        : null,
    );
    lastQuotaTickRef.current = Date.now();
  }, []);

  const refreshQuotas = useCallback(
    async (manual = false) => {
      if (manual) setQuotaRefreshing(true);
      try {
        const src = await api.getSourcingStatus();
        applyQuotas(src);
        if (manual) notify('API quotas refreshed.');
      } catch {
        if (manual) notify('Could not refresh API quotas.', true);
      } finally {
        if (manual) setQuotaRefreshing(false);
      }
    },
    [applyQuotas, notify],
  );

  const refreshJobsTick = useCallback(async () => {
    try {
      const [an, baseJobs] = await Promise.all([
        api.getAnalytics(),
        api.listJobs({ sort: 'acceptability_desc', include_jd: false }),
      ]);
      setAnalytics(an);
      setAllJobs(baseJobs);
      if (hasPipelineApiFilterRef.current) {
        await refreshPipelineFilteredRef.current();
      } else {
        setFilteredJobs(null);
      }
      if (Date.now() - lastQuotaTickRef.current > 30_000) {
        void refreshQuotas(false);
      }
    } catch {
      // ignore transient tick errors
    }
  }, [refreshQuotas]);

  const refreshAll = useCallback(async () => {
    try {
      await api.health();
      setOnline(true);
      lastRefreshAtRef.current = Date.now();
      const [an, baseJobs, co, pr, rv, ab, ct, src, cfgData, meta] = await Promise.all([
        api.getAnalytics(),
        api.listJobs({ sort: 'acceptability_desc', include_jd: false }),
        api.listCompanies(),
        api.getProfile(),
        api.listResumes(),
        api.listAnswers(),
        api.listContacts(),
        api.getSourcingStatus(),
        api.getConfig().catch(() => null),
        api.getJobsMeta().catch(() => null),
      ]);
      if (meta?.source_facets) setSourceFacets(meta.source_facets);
      if (cfgData && !hideMismatchInitRef.current) {
        setHideAiMismatch(cfgData.runtime.default_hide_ai_mismatch);
        hideMismatchInitRef.current = true;
      }
      setAnalytics(an);
      setAllJobs(baseJobs);
      setCompanies(co);
      setProfile(pr);
      setResumes(rv);
      setAnswers(ab);
      setContacts(ct);
      applyQuotas(src);
      if (hasPipelineApiFilterRef.current) {
        await refreshPipelineFilteredRef.current();
      } else {
        setFilteredJobs(null);
      }
    } catch {
      setOnline(false);
    } finally {
      setInitialLoading(false);
    }
  }, [applyQuotas]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [route]);

  const jobsMountSkippedRef = useRef(false);
  useEffect(() => {
    if (!jobsMountSkippedRef.current) {
      jobsMountSkippedRef.current = true;
      return;
    }
    if (!hasPipelineApiFilter) {
      setFilteredJobs(null);
      return;
    }
    refreshPipelineFiltered();
  }, [hasPipelineApiFilter, refreshPipelineFiltered]);

  const handleLoadDemo = async () => {
    try {
      const res = await api.seedDemo();
      notify(`Loaded ${res.added_jobs} sample jobs and ${res.added_companies} sample companies.`);
      await refreshAll();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to load demo data', true);
    }
  };

  const handleRequestMarkApplied = useCallback((job: Job) => {
    setAppliedJob(job);
  }, []);

  const handleSkipAppliedSave = useCallback(
    async (job: Job) => {
      await api.updateJob(job.id, { status: 'applied' });
      notify(`Marked ${job.company_name} — ${job.title} as Applied.`);
      await refreshAll();
    },
    [notify, refreshAll],
  );

  const openJobInPipeline = useCallback((job: Job) => {
    setSelectedPipelineJobId(job.id);
    setJobsView('split');
    setSearch('');
    setDebouncedSearch('');
    setStatusFilter('');
    setAtsFilter('');
    setSelectedSources([]);
    setJobsQuickFilter('all');
    setHideAiMismatch(false);
    setRoute('pipeline');
  }, []);

  const dueFollowUpsCount = analytics?.due_follow_ups?.length ?? 0;

  const activeApplicationsCount = useMemo(() => {
    if (analytics?.by_status) {
      let total = 0;
      for (const st of PIPELINE_STATUSES) {
        total += analytics.by_status[st] ?? 0;
      }
      return total;
    }
    return allJobs.filter(isInPipeline).length;
  }, [analytics, allJobs]);

  const paletteActions = useMemo<CommandPaletteAction[]>(
    () => [
      { id: 'go-focus', group: 'Navigate', label: 'Focus', sublabel: 'Due follow-ups and top roles', onSelect: () => setRoute('focus') },
      { id: 'go-pipeline', group: 'Navigate', label: 'Pipeline', sublabel: 'Split-pane reading & triage cockpit', onSelect: () => setRoute('pipeline') },
      { id: 'go-apps-list', group: 'Navigate', label: 'Applications · List', sublabel: 'Active roles & referrers', onSelect: () => { setAppsTab('list'); setRoute('applications'); } },
      { id: 'go-apps-board', group: 'Navigate', label: 'Applications · Board', sublabel: 'Active-only Kanban board', onSelect: () => { setAppsTab('board'); setRoute('applications'); } },
      { id: 'go-apps-contacts', group: 'Navigate', label: 'Applications · Contacts', sublabel: 'Recruiters & referrers directory', onSelect: () => { setAppsTab('contacts'); setRoute('applications'); } },
      { id: 'go-insights', group: 'Navigate', label: 'Insights', sublabel: 'Funnel analytics, data health & outcomes', onSelect: () => setRoute('insights') },
      { id: 'set-sources', group: 'Settings', label: 'Sources & Sync', sublabel: 'On-Demand Sync, Search APIs & cooldowns', onSelect: () => { setSettingsSection('sources'); setRoute('settings'); } },
      { id: 'set-watchlist', group: 'Settings', label: 'Watchlist & ATS', sublabel: 'Target companies & direct boards', onSelect: () => { setSettingsSection('watchlist'); setRoute('settings'); } },
      { id: 'set-profile', group: 'Settings', label: 'Profile & Resumes', sublabel: 'Vault, resume variants & answer bank', onSelect: () => { setSettingsSection('profile'); setRoute('settings'); } },
      { id: 'set-rules', group: 'Settings', label: 'Targeting & Scoring', sublabel: 'Personal config & scoring thresholds', onSelect: () => { setSettingsSection('rules'); setRoute('settings'); } },
      { id: 'set-blocklist', group: 'Settings', label: 'Blocklist', sublabel: 'Excluded companies & staffing filters', onSelect: () => { setSettingsSection('blocklist'); setRoute('settings'); } },
      { id: 'set-regex', group: 'Settings', label: 'Regex Rules (Adv)', sublabel: 'Title & JD filters + dry-run tester', onSelect: () => { setSettingsSection('regex'); setRoute('settings'); } },
      { id: 'set-quotas', group: 'Settings', label: 'Quotas & Gmail', sublabel: 'Email alerts status & API budgets', onSelect: () => { setSettingsSection('quotas'); setRoute('settings'); } },
      { id: 'act-add-job', group: 'Actions', label: 'Add Job', sublabel: 'Create a manual job entry', onSelect: () => setShowAddJob(true) },
      { id: 'act-import-alert', group: 'Actions', label: 'Import Alert', sublabel: 'Parse links from a job alert email', onSelect: () => setShowImportAlert(true) },
      { id: 'act-theme', group: 'Actions', label: theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode', onSelect: () => setTheme((t) => (t === 'dark' ? 'light' : 'dark')) },
      { id: 'act-refresh', group: 'Actions', label: 'Refresh Data', sublabel: 'Reload jobs, analytics, and quotas', onSelect: () => { void refreshAll(); notify('Data refreshed.'); } },
    ],
    [theme, refreshAll, notify],
  );

  const contentClass =
    route === 'pipeline' && jobsView === 'split'
      ? 'content split-mode'
      : route === 'applications' && appsTab === 'board'
        ? 'content apps-board-mode'
        : 'content';

  return (
    <SyncProvider onDataChanged={refreshAll} onJobsTick={refreshJobsTick} notify={notify}>
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-icon">
              <Briefcase size={17} />
            </div>
            <span>Job Applier</span>
          </div>

          <button
            type="button"
            className="rd-cmd-trigger"
            onClick={() => setPaletteOpen(true)}
            aria-label="Open Command Palette"
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
              <Search size={14} />
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>Search or jump…</span>
            </span>
            <kbd className="rd-palette-kbd">{isMac ? '⌘K' : 'Ctrl K'}</kbd>
          </button>

          <nav className="nav-list" aria-label="Main navigation">
            <button
              className={`nav-item ${route === 'focus' ? 'active' : ''}`}
              onClick={() => setRoute('focus')}
            >
              <Target size={17} />
              <span>Focus</span>
              {dueFollowUpsCount > 0 && <span className="rd-nav-badge">{dueFollowUpsCount}</span>}
            </button>
            <button
              className={`nav-item ${route === 'pipeline' ? 'active' : ''}`}
              onClick={() => setRoute('pipeline')}
            >
              <Briefcase size={17} />
              <span>Pipeline</span>
            </button>
            <button
              className={`nav-item ${route === 'applications' ? 'active' : ''}`}
              onClick={() => setRoute('applications')}
            >
              <CheckSquare size={17} />
              <span>Applications</span>
              {activeApplicationsCount > 0 && (
                <span className="rd-nav-badge">{activeApplicationsCount}</span>
              )}
            </button>
            <div className="rd-sidebar-section-label">Workspace</div>
            <button
              className={`nav-item ${route === 'settings' ? 'active' : ''}`}
              onClick={() => setRoute('settings')}
            >
              <Settings size={17} />
              <span>Settings</span>
            </button>
            <button
              className={`nav-item ${route === 'insights' ? 'active' : ''}`}
              onClick={() => setRoute('insights')}
            >
              <BarChart3 size={17} />
              <span>Insights</span>
            </button>
          </nav>

          <div className="sidebar-footer">
            <SidebarLiveSync
              onOpenSources={() => {
                setSettingsSection('sources');
                setRoute('settings');
              }}
              lastRefreshAtRef={lastRefreshAtRef}
              onQuietRefresh={refreshAll}
            />
            <SidebarGeminiStatus onOpenJobs={() => setRoute('pipeline')} />
            {(serpQuota || jsearchQuota) && (
              <div className="sidebar-quota">
                <div className="sidebar-quota-head">
                  <span>API Quotas</span>
                  <button
                    type="button"
                    className="sidebar-quota-refresh"
                    onClick={() => refreshQuotas(true)}
                    disabled={quotaRefreshing}
                    aria-label="Refresh API quotas"
                    title="Refresh API quotas (0 search credits)"
                  >
                    <RefreshCw size={12} className={quotaRefreshing ? 'spin' : ''} />
                  </button>
                </div>
                {serpQuota && (() => {
                  const pct = serpQuota.limit > 0 ? Math.min(100, Math.round((serpQuota.used / serpQuota.limit) * 100)) : 0;
                  const left = Math.max(0, serpQuota.limit - serpQuota.used);
                  const barColor = pct >= 95 ? 'var(--danger)' : pct >= 80 ? 'var(--warning)' : 'var(--primary)';
                  return (
                    <div
                      className="sidebar-quota-row"
                      title={`SerpApi · ${serpQuota.used}/${serpQuota.limit} used · ${left} left${serpQuota.daysUntilReset ? ` · resets in ${serpQuota.daysUntilReset}d` : ''} · free account lookup`}
                    >
                      <div className="sidebar-quota-line">
                        <span>SerpApi</span>
                        <span className="tabular">
                          <strong>{serpQuota.used}</strong>/{serpQuota.limit}
                        </span>
                      </div>
                      <div className="sidebar-quota-bar">
                        <div style={{ width: `${pct}%`, background: barColor }} />
                      </div>
                      {serpQuota.daysUntilReset ? (
                        <div className="sidebar-quota-meta">
                          {left} left · resets {serpQuota.daysUntilReset}d
                        </div>
                      ) : null}
                    </div>
                  );
                })()}
                {jsearchQuota && (() => {
                  const left = jsearchQuota.remaining ?? Math.max(0, jsearchQuota.limit - jsearchQuota.used);
                  const pct = jsearchQuota.limit > 0 ? Math.min(100, Math.round((jsearchQuota.used / jsearchQuota.limit) * 100)) : 0;
                  const barColor = pct >= 95 ? 'var(--danger)' : pct >= 80 ? 'var(--warning)' : 'var(--primary)';
                  return (
                    <div
                      className="sidebar-quota-row"
                      title={`JSearch · ${jsearchQuota.used}/${jsearchQuota.limit} used · ${left} left · resets in ${jsearchQuota.daysUntilReset ?? '?'}d · next sync budget: ${jsearchQuota.nextSyncBudget ?? '?'} cr`}
                    >
                      <div className="sidebar-quota-line">
                        <span>JSearch</span>
                        <span className="tabular">
                          <strong>{jsearchQuota.used}</strong>/{jsearchQuota.limit}
                        </span>
                      </div>
                      <div className="sidebar-quota-bar">
                        <div style={{ width: `${pct}%`, background: barColor }} />
                      </div>
                      <div className="sidebar-quota-meta">
                        {left} left
                        {jsearchQuota.daysUntilReset ? ` · resets ${jsearchQuota.daysUntilReset}d` : ''}
                      </div>
                    </div>
                  );
                })()}
              </div>
            )}
            <div>
              <span className={`status-dot ${online ? '' : 'offline'}`} />
              {online ? 'Local API Connected' : 'API Offline (port 8000)'}
            </div>
            <div style={{ color: 'var(--text-subtle)' }}>Manual On-Demand Sync</div>
          </div>
        </aside>

        <div className="main-area">
          <header className="topbar">
            <h1 className="topbar-title">{PAGE_TITLES[route]}</h1>
            <div className="topbar-actions">
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
                title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
                aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
              >
                {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
                {theme === 'dark' ? 'Light' : 'Dark'}
              </button>
              <button className="btn btn-sm" onClick={() => setShowImportAlert(true)} title="Import links from job-alert email">
                <Mail size={14} /> Import Alert
              </button>
              <button className="btn btn-primary btn-sm" onClick={() => setShowAddJob(true)}>
                <Plus size={15} /> Add Job
              </button>
            </div>
          </header>

          <main className={contentClass}>
            {!online && (
              <div className="alert alert-warn" style={{ marginBottom: 16 }}>
                Could not reach the FastAPI backend on <code>http://127.0.0.1:8000</code>. Make sure the backend server is running.
              </div>
            )}

            {route === 'focus' && (
              <FocusPage
                jobs={allJobs}
                analytics={analytics}
                loading={initialLoading}
                companiesCount={companies.length}
                enterprisePortalCount={enterprisePortalCount}
                onOpenPipelineJob={openJobInPipeline}
                onNavigatePipeline={(pill) => {
                  if (pill) setJobsQuickFilter(pill);
                  setRoute('pipeline');
                }}
                onNavigateApplications={() => setRoute('applications')}
                onNavigateSettings={() => {
                  setSettingsSection('sources');
                  setRoute('settings');
                }}
                onRequestMarkApplied={handleRequestMarkApplied}
                onLoadDemo={handleLoadDemo}
                onAddJob={() => setShowAddJob(true)}
                onRefresh={refreshAll}
                notify={notify}
              />
            )}

            {route === 'pipeline' && (
              <JobsPage
                jobs={pipelineJobs}
                search={search}
                onSearchChange={setSearch}
                statusFilter={statusFilter}
                onStatusFilterChange={setStatusFilter}
                atsFilter={atsFilter}
                onAtsFilterChange={setAtsFilter}
                selectedSources={selectedSources}
                onSelectedSourcesChange={setSelectedSources}
                sourceFacets={sourceFacets}
                sortBy={sortBy}
                onSortByChange={setSortBy}
                view={jobsView}
                onViewChange={setJobsView}
                quickFilter={jobsQuickFilter}
                onQuickFilterChange={setJobsQuickFilter}
                hideAiMismatch={hideAiMismatch}
                onHideAiMismatchChange={setHideAiMismatch}
                selectedJobId={selectedPipelineJobId}
                onSelectedJobIdChange={setSelectedPipelineJobId}
                resumes={resumes}
                contacts={contacts}
                onRequestMarkApplied={handleRequestMarkApplied}
                onOpenJob={(id, qIds) => {
                  setDrawerQueueIds(qIds || []);
                  setOpenJobId(id);
                }}
                onRefresh={refreshAll}
                notify={notify}
              />
            )}

            {route === 'applications' && (
              <ApplicationsPage
                jobs={allJobs}
                contacts={contacts}
                tab={appsTab}
                onTabChange={setAppsTab}
                onOpenJob={(id, qIds) => {
                  setDrawerQueueIds(qIds || []);
                  setOpenJobId(id);
                }}
                onRequestMarkApplied={handleRequestMarkApplied}
                onRefresh={refreshAll}
                notify={notify}
              />
            )}

            {route === 'settings' && (
              <SettingsPage
                section={settingsSection}
                onSectionChange={setSettingsSection}
                companies={companies}
                profile={profile}
                resumes={resumes}
                answers={answers}
                onRefresh={refreshAll}
                notify={notify}
              />
            )}

            {route === 'insights' && (
              <InsightsPage
                analytics={analytics}
                onNavigatePipeline={(pill) => {
                  if (pill) setJobsQuickFilter(pill);
                  setRoute('pipeline');
                }}
                onNavigateApplications={() => setRoute('applications')}
              />
            )}
          </main>
        </div>

        <CommandPalette
          open={paletteOpen}
          onClose={() => setPaletteOpen(false)}
          actions={paletteActions}
          jobs={allJobs}
          companies={companies}
          onSelectJob={openJobInPipeline}
          onSelectCompany={() => {
            setSettingsSection('watchlist');
            setRoute('settings');
          }}
        />

        {appliedJob && (
          <AppliedCaptureModal
            job={appliedJob}
            resumes={resumes}
            onClose={() => setAppliedJob(null)}
            onSaved={() => {
              void refreshAll();
            }}
            onSkipSave={handleSkipAppliedSave}
            notify={notify}
          />
        )}

        {showAddJob && (
          <AddJobModal
            onClose={() => setShowAddJob(false)}
            onCreated={refreshAll}
            notify={notify}
          />
        )}

        {showImportAlert && (
          <ImportAlertModal
            onClose={() => setShowImportAlert(false)}
            onImported={refreshAll}
            notify={notify}
          />
        )}

        {openJobId !== null && (
          <JobDetailDrawer
            jobId={openJobId}
            resumes={resumes}
            queueIds={drawerQueueIds}
            onNavigateJob={(id) => setOpenJobId(id)}
            onClose={() => setOpenJobId(null)}
            onChanged={refreshAll}
            notify={notify}
          />
        )}

        {toast && (
          <div
            className={`toast ${toast.isError ? 'error' : ''}`}
            role={toast.isError ? 'alert' : 'status'}
            aria-live="polite"
          >
            {toast.msg}
          </div>
        )}
      </div>
    </SyncProvider>
  );
}
