import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
  BackendTaskStatus,
  Company,
  Contact,
  Job,
  Profile,
  ResumeVariant,
  SourceFacet,
} from './types';
import { AddJobModal } from './components/AddJobModal';
import { AppliedCaptureModal, type AppliedCaptureDefaults } from './components/AppliedCaptureModal';
import { CommandPalette, type CommandPaletteAction } from './components/CommandPalette';
import { ErrorBoundary } from './components/ErrorBoundary';
import { ImportAlertModal } from './components/ImportAlertModal';
import { SyncProvider, useSync } from './context/SyncContext';
import { FocusPage } from './pages/FocusPage';
import { JobsPage, type JobsViewMode } from './pages/JobsPage';
import type { ApplicationsTab } from './pages/ApplicationsPage';
import type { SettingsSection } from './pages/SettingsPage';

const ApplicationsPage = lazy(() =>
  import('./pages/ApplicationsPage').then((m) => ({ default: m.ApplicationsPage })),
);
const SettingsPage = lazy(() =>
  import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })),
);
const InsightsPage = lazy(() =>
  import('./pages/InsightsPage').then((m) => ({ default: m.InsightsPage })),
);
const JobDetailDrawer = lazy(() =>
  import('./components/JobDetailDrawer').then((m) => ({ default: m.JobDetailDrawer })),
);
import {
  PIPELINE_STATUSES,
  QUICK_FILTERS,
  type QuickFilter,
  isAppliedOrBeyond,
  isClosedOutcome,
  isInPipeline,
} from './utils/jobFilters';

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
  const qIdx = raw.indexOf('?');
  const pathPart = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
  const [head, sub] = pathPart.split('/').map((s) => (s || '').toLowerCase());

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

function buildCanonicalHash(
  route: Route,
  settingsSection: SettingsSection,
  appsTab: ApplicationsTab,
  currentHash = window.location.hash,
): string {
  if (route === 'settings') {
    if (settingsSection === 'sources') {
      const clean = currentHash.replace(/^#\/?/, '').split('?')[0].toLowerCase();
      if (clean === 'settings/sources/health' || clean === 'companies/health') {
        return '#/settings/sources/health';
      }
      return '#/settings/sources';
    }
    if (settingsSection === 'watchlist') {
      const qIdx = currentHash.indexOf('?');
      if (qIdx >= 0) {
        const params = new URLSearchParams(currentHash.slice(qIdx + 1));
        const q = params.get('q');
        if (q) return `#/settings/watchlist?q=${encodeURIComponent(q)}`;
      }
    }
    return `#/settings/${settingsSection}`;
  }
  if (route === 'applications' && appsTab !== 'list') return `#/applications/${appsTab}`;
  return `#/${route}`;
}

function getTaskWarningCount(t: BackendTaskStatus): number {
  const summary = (t.summary || {}) as Record<string, unknown>;
  const summaryErrCount = Array.isArray(summary.errors) ? summary.errors.length : 0;
  let logErrCount = 0;
  if (Array.isArray(t.logs)) {
    for (const entry of t.logs) {
      if (entry.status === 'error') logErrCount += 1;
    }
  }
  let count = summaryErrCount > 0 ? summaryErrCount : logErrCount;
  if (summary.error) count += 1;
  if (count === 0 && /warn|error|fail/i.test(t.phase || '')) count = 1;
  return count;
}

function getTaskBannerTone(t: BackendTaskStatus, isRunning: boolean): {
  toneClass: string;
  warningCount: number;
} {
  if (isRunning) return { toneClass: '', warningCount: 0 };
  if (t.status === 'failed' || Boolean(t.error)) return { toneClass: 'is-error', warningCount: 1 };
  const warningCount = getTaskWarningCount(t);
  if (t.status === 'cancelled' || warningCount > 0) return { toneClass: 'is-warning', warningCount };
  return { toneClass: 'is-success', warningCount: 0 };
}

function SidebarTaskBanner({
  onOpenSources,
  onOpenJobs,
  lastRefreshAtRef,
  onQuietRefresh,
}: {
  onOpenSources: () => void;
  onOpenJobs: () => void;
  lastRefreshAtRef: React.MutableRefObject<number>;
  onQuietRefresh: () => void | boolean | Promise<void | boolean>;
}) {
  const {
    task,
    running,
    doneCount,
    totalCount,
    phase,
    currentLabel,
    pollNow,
    clearLogs,
    geminiTask,
    geminiRunning,
    clearGeminiLogs,
  } = useSync();

  useEffect(() => {
    let failures = 0;
    let blockedUntil = 0;
    const onFocus = () => {
      if (Date.now() < blockedUntil) return;
      pollNow().then((snap) => {
        const isBusy = snap ? snap.status === 'running' : running;
        if (!isBusy && Date.now() - lastRefreshAtRef.current > 20_000) {
          Promise.resolve(onQuietRefresh())
            .then((ok) => {
              if (ok === false) {
                failures += 1;
                blockedUntil = Date.now() + Math.min(300_000, 15_000 * 2 ** Math.min(failures, 4));
              } else {
                failures = 0;
                blockedUntil = 0;
              }
            })
            .catch(() => {
              failures += 1;
              blockedUntil = Date.now() + Math.min(300_000, 15_000 * 2 ** Math.min(failures, 4));
            });
        }
      });
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [pollNow, running, lastRefreshAtRef, onQuietRefresh]);

  const showSync = running || task.status !== 'idle';
  const showGemini = geminiRunning || geminiTask.status !== 'idle';
  const announceText = useMemo(() => {
    const parts: string[] = [];
    if (showSync) {
      parts.push(running ? `${task.title || 'Sync'}: ${phase || 'Running'}` : `${task.title || 'Task'} ${task.status}`);
    }
    if (showGemini) {
      parts.push(geminiRunning ? `Gemini AI Verify: ${geminiTask.phase || 'Running'}` : `Gemini AI Verify ${geminiTask.status}`);
    }
    return parts.join('. ');
  }, [showSync, running, task.title, task.status, phase, showGemini, geminiRunning, geminiTask.phase, geminiTask.status]);

  if (!showSync && !showGemini) return null;

  const syncTone = showSync ? getTaskBannerTone(task, running) : null;
  const geminiTone = showGemini ? getTaskBannerTone(geminiTask, geminiRunning) : null;
  const syncPct = totalCount > 0 ? Math.min(100, Math.round((doneCount / totalCount) * 100)) : running ? 12 : 100;
  const geminiPct =
    geminiTask.total > 0
      ? Math.min(100, Math.round((geminiTask.done / geminiTask.total) * 100))
      : geminiRunning
        ? 8
        : 100;

  const syncLabel = running
    ? task.title || 'Sync running…'
    : task.status === 'failed'
      ? `${task.title || 'Task'} failed`
      : task.status === 'cancelled'
        ? `${task.title || 'Task'} cancelled`
        : syncTone && syncTone.warningCount > 0
          ? `Completed with ${syncTone.warningCount} warning${syncTone.warningCount === 1 ? '' : 's'}`
          : 'Last job done';

  const geminiLabel = geminiRunning
    ? 'Gemini AI Verify'
    : geminiTask.status === 'failed'
      ? 'Gemini failed'
      : geminiTask.status === 'cancelled'
        ? 'Gemini paused'
        : geminiTone && geminiTone.warningCount > 0
          ? `Gemini done (${geminiTone.warningCount} warn)`
          : 'Gemini verified';

  return (
    <div className="rd-sidebar-task-banner">
      <div className="rd-sr-only" aria-live="polite" aria-atomic="true">
        {announceText}
      </div>
      {showSync && syncTone && (
        <div
          className={`rd-sidebar-task ${syncTone.toneClass}`}
          title={currentLabel || task.error || phase || task.title}
        >
          <div className="rd-sidebar-task-row">
            <button type="button" className="rd-sidebar-task-link" onClick={onOpenSources}>
              {syncLabel}
            </button>
            {totalCount > 0 && (
              <span className="rd-sidebar-task-count tabular">
                {doneCount}/{totalCount}
              </span>
            )}
            {!running && (
              <button
                type="button"
                className="rd-sidebar-task-dismiss"
                onClick={(e) => {
                  e.stopPropagation();
                  void clearLogs();
                }}
                aria-label="Dismiss last job notice"
                title="Dismiss"
              >
                <X size={14} aria-hidden="true" />
              </button>
            )}
          </div>
          {running ? (
            <div className="rd-sidebar-task-bar">
              <div style={{ width: `${syncPct}%` }} />
            </div>
          ) : (
            <button type="button" className="rd-sidebar-task-detail" onClick={onOpenSources}>
              {task.error ? `${task.title || 'Task'}: ${task.error}` : `${task.title}: ${task.phase}`}
            </button>
          )}
        </div>
      )}

      {showGemini && geminiTone && (
        <div
          className={`rd-sidebar-task ${geminiTone.toneClass}`}
          title={geminiTask.error || geminiTask.phase || 'Gemini AI Verify'}
        >
          <div className="rd-sidebar-task-row">
            <button type="button" className="rd-sidebar-task-link" onClick={onOpenJobs}>
              {geminiLabel}
            </button>
            {geminiTask.total > 0 && (
              <span className="rd-sidebar-task-count tabular">
                {geminiTask.done}/{geminiTask.total}
              </span>
            )}
            {!geminiRunning && (
              <button
                type="button"
                className="rd-sidebar-task-dismiss"
                onClick={(e) => {
                  e.stopPropagation();
                  void clearGeminiLogs();
                }}
                aria-label="Dismiss Gemini notice"
                title="Dismiss"
              >
                <X size={14} aria-hidden="true" />
              </button>
            )}
          </div>
          {geminiRunning && (
            <div className="rd-sidebar-task-bar">
              <div style={{ width: `${geminiPct}%` }} />
            </div>
          )}
          {!geminiRunning && geminiTask.error && (
            <button type="button" className="rd-sidebar-task-detail" onClick={onOpenJobs}>
              {geminiTask.error}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function TopbarStatusPill({ online }: { online: boolean }) {
  const { task, running, doneCount, totalCount, geminiTask, geminiRunning, sseConnected } = useSync();
  if (!online) {
    return (
      <span className="topbar-status-pill is-error" role="status">
        Offline
      </span>
    );
  }
  if (running) {
    const pct = totalCount > 0 ? Math.min(100, Math.round((doneCount / totalCount) * 100)) : 0;
    return (
      <span className="topbar-status-pill is-syncing" role="status">
        Syncing {pct}%
      </span>
    );
  }
  if (geminiRunning) {
    const pct = geminiTask.total > 0 ? Math.min(100, Math.round((geminiTask.done / geminiTask.total) * 100)) : 0;
    return (
      <span className="topbar-status-pill is-syncing" role="status">
        Verifying {pct}%
      </span>
    );
  }
  if (task.status === 'failed' || geminiTask.status === 'failed') {
    return (
      <span className="topbar-status-pill is-error" role="status">
        Sync failed
      </span>
    );
  }
  const warningCount =
    (task.status !== 'idle' ? getTaskWarningCount(task) : 0) +
    (geminiTask.status !== 'idle' ? getTaskWarningCount(geminiTask) : 0);
  if (warningCount > 0) {
    return (
      <span className="topbar-status-pill is-warning" role="status">
        {warningCount} warning{warningCount === 1 ? '' : 's'}
      </span>
    );
  }
  if (!sseConnected) {
    return (
      <span className="topbar-status-pill is-warning" role="status">
        Reconnecting
      </span>
    );
  }
  return null;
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
      if (parsed.route === 'applications') {
        setAppsTab(parsed.appsTab ?? 'list');
      }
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
  const [appliedJobState, setAppliedJobState] = useState<{ job: Job; defaults?: AppliedCaptureDefaults } | null>(null);
  const [detailVersion, setDetailVersion] = useState<number>(0);
  const [metaLoaded, setMetaLoaded] = useState<boolean>(false);
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        const hasOpenModalOrDrawer =
          showAddJob ||
          showImportAlert ||
          appliedJobState !== null ||
          openJobId !== null ||
          Boolean(document.querySelector('[role="dialog"][aria-modal="true"]'));
        if (!paletteOpen && hasOpenModalOrDrawer) return;
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [paletteOpen, showAddJob, showImportAlert, appliedJobState, openJobId]);

  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [allJobs, setAllJobs] = useState<Job[]>([]);
  const [filteredJobs, setFilteredJobs] = useState<Job[] | null>(null);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [enterprisePortalCount, setEnterprisePortalCount] = useState<number | undefined>(undefined);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [resumes, setResumes] = useState<ResumeVariant[]>([]);
  const [answers, setAnswers] = useState<AnswerBankItem[]>([]);
  const [contacts, setContacts] = useState<Contact[]>([]);

  // Persisted across F5 reloads: selectedSources, jobsView, jobsQuickFilter, sortBy, hideAiMismatch.
  // Session-only (preserved across tab switches, reset on F5): search, statusFilter, atsFilter.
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
  const [sortBy, setSortBy] = useState(() => {
    try {
      return localStorage.getItem('job_applier_sort_by_v1') || 'acceptability_desc';
    } catch {
      return 'acceptability_desc';
    }
  });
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
      if (v && (QUICK_FILTERS as readonly string[]).includes(v)) {
        return v as QuickFilter;
      }
    } catch {
      // ignore
    }
    return 'recommended';
  });
  const [ephemeralQuickFilter, setEphemeralQuickFilter] = useState<QuickFilter | null>(null);
  const [hideAiMismatch, setHideAiMismatch] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('job_applier_hide_ai_mismatch_v1');
      if (saved === 'true') return true;
      if (saved === 'false') return false;
    } catch {
      // ignore
    }
    return true;
  });
  const [ephemeralHideAiMismatch, setEphemeralHideAiMismatch] = useState<boolean | null>(null);
  const hideMismatchInitRef = useRef<boolean>((() => {
    try {
      const saved = localStorage.getItem('job_applier_hide_ai_mismatch_v1');
      return saved === 'true' || saved === 'false';
    } catch {
      return false;
    }
  })());

  const effectiveQuickFilter: QuickFilter = ephemeralQuickFilter ?? jobsQuickFilter;
  const effectiveHideAiMismatch: boolean = ephemeralHideAiMismatch ?? hideAiMismatch;

  const handleQuickFilterChange = useCallback((next: QuickFilter) => {
    setEphemeralQuickFilter(null);
    setJobsQuickFilter(next);
  }, []);

  const handleHideAiMismatchChange = useCallback((next: boolean) => {
    setEphemeralHideAiMismatch(null);
    setHideAiMismatch(next);
    hideMismatchInitRef.current = true;
    try {
      localStorage.setItem('job_applier_hide_ai_mismatch_v1', String(next));
    } catch {
      /* ignore */
    }
  }, []);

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

  useEffect(() => {
    try {
      localStorage.setItem('job_applier_sort_by_v1', sortBy);
    } catch {
      /* ignore */
    }
  }, [sortBy]);

  useEffect(
    () => () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
    },
    [],
  );

  const notify = useCallback((msg: string, isError = false) => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    setToast({ msg, isError });
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null);
      toastTimerRef.current = null;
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
      } catch (err) {
      if (seq === jobsReqSeqRef.current && err instanceof TypeError) {
        setOnline(false);
      } else if (seq === jobsReqSeqRef.current) {
        notify(err instanceof Error ? err.message : 'Failed to load filtered jobs.', true);
      }
    }
  }, [debouncedSearch, statusFilter, atsFilter, selectedSources, sortBy, hasPipelineApiFilter, notify]);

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

  const refreshJobsAndAnalytics = useCallback(async () => {
    const useFiltered = hasPipelineApiFilterRef.current;
    const [anRes, jobsRes, metaRes] = await Promise.allSettled([
      api.getAnalytics(),
      useFiltered
        ? refreshPipelineFilteredRef.current().then(() => null)
        : api.listJobs({ sort: 'acceptability_desc', include_jd: false }),
      api.getJobsMeta(),
    ]);
    if (anRes.status === 'fulfilled') setAnalytics(anRes.value);
    if (!useFiltered && jobsRes.status === 'fulfilled' && Array.isArray(jobsRes.value)) {
      setAllJobs(jobsRes.value);
      setFilteredJobs(null);
    }
    if (metaRes.status === 'fulfilled' && metaRes.value?.source_facets) {
      setSourceFacets(metaRes.value.source_facets);
      setMetaLoaded(true);
    }
    setDetailVersion((v) => v + 1);
    lastRefreshAtRef.current = Date.now();
    const ok = anRes.status === 'fulfilled' && jobsRes.status === 'fulfilled' && metaRes.status === 'fulfilled';
    setOnline(ok || anRes.status === 'fulfilled' || jobsRes.status === 'fulfilled');
    return [anRes, jobsRes, metaRes];
  }, []);

  const refreshQuietOnFocus = useCallback(async (): Promise<boolean> => {
    const res = await refreshJobsAndAnalytics();
    return res.every((r) => r.status === 'fulfilled');
  }, [refreshJobsAndAnalytics]);

  const refreshCompanies = useCallback(async () => {
    const coRes = await Promise.allSettled([api.listCompanies()]);
    if (coRes[0].status === 'fulfilled') setCompanies(coRes[0].value);
    return coRes;
  }, []);

  const refreshVault = useCallback(async () => {
    const res = await Promise.allSettled([api.getProfile(), api.listResumes(), api.listAnswers()]);
    if (res[0].status === 'fulfilled') setProfile(res[0].value);
    if (res[1].status === 'fulfilled') setResumes(res[1].value);
    if (res[2].status === 'fulfilled') setAnswers(res[2].value);
    return res;
  }, []);

  const refreshContacts = useCallback(async () => {
    const res = await Promise.allSettled([api.listContacts()]);
    if (res[0].status === 'fulfilled') setContacts(res[0].value);
    return res;
  }, []);

  const refreshJobsTick = useCallback(async () => {
    try {
      const [anRes, jobsRes] = await Promise.allSettled([
        api.getAnalytics(),
        api.listJobs({ sort: 'acceptability_desc', include_jd: false }),
      ]);
      if (anRes.status === 'fulfilled') setAnalytics(anRes.value);
      if (jobsRes.status === 'fulfilled') setAllJobs(jobsRes.value);
      if (hasPipelineApiFilterRef.current) {
        await refreshPipelineFilteredRef.current();
      } else if (jobsRes.status === 'fulfilled') {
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
    } catch {
      setOnline(false);
      setInitialLoading(false);
      return;
    }

    try {
      const [jobsGroup, coGroup, vaultGroup, ctGroup, srcRes, cfgRes] = await Promise.all([
        refreshJobsAndAnalytics(),
        refreshCompanies(),
        refreshVault(),
        refreshContacts(),
        api.getSourcingStatus().then(
          (value) => ({ status: 'fulfilled' as const, value }),
          (reason) => ({ status: 'rejected' as const, reason }),
        ),
        api.getConfig().then(
          (value) => ({ status: 'fulfilled' as const, value }),
          (reason) => ({ status: 'rejected' as const, reason }),
        ),
      ]);

      if (srcRes.status === 'fulfilled') applyQuotas(srcRes.value);
      if (cfgRes.status === 'fulfilled' && !hideMismatchInitRef.current) {
        setHideAiMismatch(cfgRes.value.runtime.default_hide_ai_mismatch);
        hideMismatchInitRef.current = true;
      }
      if (hasPipelineApiFilterRef.current) {
        const list = await api.listJobs({ sort: 'acceptability_desc', include_jd: false }).catch(() => null);
        if (list) setAllJobs(list);
      }

      const settled = [...jobsGroup, ...coGroup, ...vaultGroup, ...ctGroup, srcRes, cfgRes];
      const failedCount = settled.filter((r) => r.status === 'rejected').length;
      if (failedCount > 0) {
        notify(`Loaded with ${failedCount} partial refresh error${failedCount === 1 ? '' : 's'}.`, true);
      }
    } finally {
      setInitialLoading(false);
    }
  }, [applyQuotas, notify, refreshCompanies, refreshContacts, refreshJobsAndAnalytics, refreshVault]);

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

  const handleRequestMarkApplied = useCallback((job: Job, defaults?: AppliedCaptureDefaults) => {
    setAppliedJobState({ job, defaults });
  }, []);

  const handleSkipAppliedSave = useCallback(
    async (job: Job) => {
      await api.updateJob(job.id, { status: 'applied' });
      notify(`Marked ${job.company_name} — ${job.title} as Applied.`);
      await refreshAll();
    },
    [notify, refreshAll],
  );

  const filterStateRef = useRef({
    search,
    debouncedSearch,
    statusFilter,
    atsFilter,
    selectedSources,
    effectiveHideAiMismatch,
    effectiveQuickFilter,
  });
  filterStateRef.current = {
    search,
    debouncedSearch,
    statusFilter,
    atsFilter,
    selectedSources,
    effectiveHideAiMismatch,
    effectiveQuickFilter,
  };

  const openJobInPipeline = useCallback(
    (job: Job) => {
      const f = filterStateRef.current;
      const targetQuickFilter: QuickFilter = isClosedOutcome(job)
        ? 'all'
        : isAppliedOrBeyond(job)
          ? 'pipeline'
          : 'all';
      const targetStatusFilter = isClosedOutcome(job) ? job.status : '';
      const clearedFilters =
        Boolean(f.search || f.debouncedSearch || f.atsFilter) ||
        f.selectedSources.length > 0 ||
        f.statusFilter !== targetStatusFilter ||
        f.effectiveQuickFilter !== targetQuickFilter ||
        f.effectiveHideAiMismatch;

      setSelectedPipelineJobId(job.id);
      setJobsView('split');
      setSearch('');
      setDebouncedSearch('');
      setStatusFilter(targetStatusFilter);
      setAtsFilter('');
      setSelectedSources([]);
      setEphemeralQuickFilter(targetQuickFilter);
      setEphemeralHideAiMismatch(false);
      setRoute('pipeline');
      if (clearedFilters) {
        notify('Temporarily bypassed filters to show this job (saved defaults unchanged).');
      }
    },
    [notify],
  );

  const dueFollowUpsCount = analytics?.due_follow_ups_total ?? analytics?.due_follow_ups?.length ?? 0;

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
      { id: 'set-profile', group: 'Settings', label: 'Profile & Resumes', sublabel: 'Profile, resume variants & answer bank', onSelect: () => { setSettingsSection('profile'); setRoute('settings'); } },
      { id: 'set-rules', group: 'Settings', label: 'Rules & Blocklist', sublabel: 'Personal config, scoring thresholds & blocklist', onSelect: () => { setSettingsSection('rules'); setRoute('settings'); } },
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
      : route === 'pipeline' && jobsView === 'table'
        ? 'content table-mode'
        : route === 'applications' && appsTab === 'board'
          ? 'content apps-board-mode'
          : 'content';

  return (
    <SyncProvider
      onDataChanged={refreshAll}
      onJobsTick={refreshJobsTick}
      jobsTickActive={route !== 'settings'}
      notify={notify}
    >
      <a
        className="skip-link"
        href="#main-content"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById('main-content')?.focus();
        }}
      >
        Skip to content
      </a>
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-icon">
              <Briefcase size={17} />
            </div>
            <span>RoleSignal</span>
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
              aria-label={
                dueFollowUpsCount > 0
                  ? `Focus (${dueFollowUpsCount} follow-ups due)`
                  : 'Focus'
              }
              title={
                dueFollowUpsCount > 0
                  ? `Focus · ${dueFollowUpsCount} follow-up${dueFollowUpsCount === 1 ? '' : 's'} due`
                  : 'Focus'
              }
              aria-current={route === 'focus' ? 'page' : undefined}
              onClick={() => setRoute('focus')}
            >
              <Target size={17} aria-hidden="true" />
              <span>Focus</span>
              {dueFollowUpsCount > 0 && (
                <span
                  className="rd-nav-badge"
                  title={`${dueFollowUpsCount} follow-up${dueFollowUpsCount === 1 ? '' : 's'} due`}
                >
                  {dueFollowUpsCount}
                </span>
              )}
            </button>
            <button
              className={`nav-item ${route === 'pipeline' ? 'active' : ''}`}
              aria-label="Pipeline"
              title="Pipeline"
              aria-current={route === 'pipeline' ? 'page' : undefined}
              onClick={() => setRoute('pipeline')}
            >
              <Briefcase size={17} aria-hidden="true" />
              <span>Pipeline</span>
            </button>
            <button
              className={`nav-item ${route === 'applications' ? 'active' : ''}`}
              aria-label={
                activeApplicationsCount > 0
                  ? `Applications (${activeApplicationsCount} active)`
                  : 'Applications'
              }
              title={
                activeApplicationsCount > 0
                  ? `Applications · ${activeApplicationsCount} active`
                  : 'Applications'
              }
              aria-current={route === 'applications' ? 'page' : undefined}
              onClick={() => {
                setAppsTab('list');
                setRoute('applications');
              }}
            >
              <CheckSquare size={17} aria-hidden="true" />
              <span>Applications</span>
              {activeApplicationsCount > 0 && (
                <span className="rd-nav-badge">{activeApplicationsCount}</span>
              )}
            </button>
            <div className="rd-sidebar-section-label">Workspace</div>
            <button
              className={`nav-item ${route === 'settings' ? 'active' : ''}`}
              aria-label="Settings"
              title="Settings"
              aria-current={route === 'settings' ? 'page' : undefined}
              onClick={() => setRoute('settings')}
            >
              <Settings size={17} aria-hidden="true" />
              <span>Settings</span>
            </button>
            <button
              className={`nav-item ${route === 'insights' ? 'active' : ''}`}
              aria-label="Insights"
              title="Insights"
              aria-current={route === 'insights' ? 'page' : undefined}
              onClick={() => setRoute('insights')}
            >
              <BarChart3 size={17} aria-hidden="true" />
              <span>Insights</span>
            </button>
          </nav>

          <div className="sidebar-footer">
            <ErrorBoundary resetKey="sidebar-task">
              <SidebarTaskBanner
                onOpenSources={() => {
                  setSettingsSection('sources');
                  setRoute('settings');
                }}
                onOpenJobs={() => setRoute('pipeline')}
                lastRefreshAtRef={lastRefreshAtRef}
                onQuietRefresh={refreshQuietOnFocus}
              />
            </ErrorBoundary>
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
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
              <h1 className="topbar-title">{PAGE_TITLES[route]}</h1>
              <TopbarStatusPill online={online} />
            </div>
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

          <main id="main-content" tabIndex={-1} className={contentClass}>
            {!online && (
              <div className="alert alert-warn" style={{ marginBottom: 16 }}>
                Could not reach the FastAPI backend on <code>http://127.0.0.1:8000</code>. Make sure the backend server is running.
              </div>
            )}

            <ErrorBoundary resetKey={route} label={PAGE_TITLES[route]}>
              <Suspense fallback={<div className="rd-card rd-empty">Loading {PAGE_TITLES[route]}…</div>}>
                {route === 'focus' && (
                  <FocusPage
                    jobs={allJobs}
                    analytics={analytics}
                    loading={initialLoading}
                    companiesCount={companies.length}
                    enterprisePortalCount={enterprisePortalCount}
                    onOpenPipelineJob={openJobInPipeline}
                    onNavigatePipeline={(pill) => {
                      if (pill) handleQuickFilterChange(pill);
                      setRoute('pipeline');
                    }}
                    onNavigateApplications={() => {
                      setAppsTab('list');
                      setRoute('applications');
                    }}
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
                    loading={initialLoading}
                    search={search}
                    onSearchChange={setSearch}
                    statusFilter={statusFilter}
                    onStatusFilterChange={setStatusFilter}
                    atsFilter={atsFilter}
                    onAtsFilterChange={setAtsFilter}
                    selectedSources={selectedSources}
                    onSelectedSourcesChange={setSelectedSources}
                    sourceFacets={sourceFacets}
                    sourcesLoading={!metaLoaded && initialLoading}
                    sortBy={sortBy}
                    onSortByChange={setSortBy}
                    view={jobsView}
                    onViewChange={setJobsView}
                    quickFilter={effectiveQuickFilter}
                    onQuickFilterChange={handleQuickFilterChange}
                    hideAiMismatch={effectiveHideAiMismatch}
                    onHideAiMismatchChange={handleHideAiMismatchChange}
                    detailVersion={detailVersion}
                    inertReadingPane={openJobId !== null}
                    selectedJobId={selectedPipelineJobId}
                    onSelectedJobIdChange={setSelectedPipelineJobId}
                    resumes={resumes}
                    contacts={contacts}
                    onRequestMarkApplied={handleRequestMarkApplied}
                    onOpenJob={(id, qIds) => {
                      setDrawerQueueIds(qIds || []);
                      setOpenJobId(id);
                    }}
                    onRefresh={refreshJobsAndAnalytics}
                    notify={notify}
                  />
                )}

                {route === 'applications' && (
                  <ApplicationsPage
                    jobs={allJobs}
                    contacts={contacts}
                    tab={appsTab}
                    onTabChange={setAppsTab}
                    onNavigatePipeline={() => setRoute('pipeline')}
                    onOpenJob={(id, qIds) => {
                      setDrawerQueueIds(qIds || []);
                      setOpenJobId(id);
                    }}
                    onRequestMarkApplied={handleRequestMarkApplied}
                    onRefresh={() => {
                      void refreshJobsAndAnalytics();
                      void refreshContacts();
                    }}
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
                    online={online}
                    onRetry={refreshAll}
                    onNavigatePipeline={(pill) => {
                      if (pill) handleQuickFilterChange(pill);
                      setRoute('pipeline');
                    }}
                    onNavigateApplications={() => {
                      setAppsTab('list');
                      setRoute('applications');
                    }}
                  />
                )}
              </Suspense>
            </ErrorBoundary>
          </main>
        </div>

        <ErrorBoundary resetKey={paletteOpen ? 'palette-open' : 'palette-closed'} label="Command Palette">
          <CommandPalette
            open={paletteOpen}
            onClose={() => setPaletteOpen(false)}
            actions={paletteActions}
            jobs={allJobs}
            companies={companies}
            onSelectJob={openJobInPipeline}
            onSelectCompany={(company) => {
              window.location.hash = `#/settings/watchlist?q=${encodeURIComponent(company.name)}`;
              setSettingsSection('watchlist');
              setRoute('settings');
            }}
          />
        </ErrorBoundary>

        {appliedJobState && (
          <ErrorBoundary resetKey={`applied-${appliedJobState.job.id}`} label="Log Application">
            <AppliedCaptureModal
              job={appliedJobState.job}
              resumes={resumes}
              initialHadReferral={appliedJobState.defaults?.initialHadReferral}
              initialChannel={appliedJobState.defaults?.initialChannel}
              initialNotes={appliedJobState.defaults?.initialNotes}
              onClose={() => setAppliedJobState(null)}
              onSaved={() => {
                void refreshAll();
              }}
              onSkipSave={handleSkipAppliedSave}
              notify={notify}
            />
          </ErrorBoundary>
        )}

        {showAddJob && (
          <ErrorBoundary resetKey="add-job" label="Add Job">
            <AddJobModal
              onClose={() => setShowAddJob(false)}
              onCreated={refreshAll}
              notify={notify}
            />
          </ErrorBoundary>
        )}

        {showImportAlert && (
          <ErrorBoundary resetKey="import-alert" label="Import Alert">
            <ImportAlertModal
              onClose={() => setShowImportAlert(false)}
              onImported={refreshAll}
              notify={notify}
            />
          </ErrorBoundary>
        )}

        {openJobId !== null && (
          <ErrorBoundary resetKey={openJobId} label="Job Drawer">
            <Suspense fallback={null}>
              <JobDetailDrawer
                jobId={openJobId}
                resumes={resumes}
                contacts={contacts}
                queueIds={drawerQueueIds}
                onNavigateJob={(id) => setOpenJobId(id)}
                onClose={() => setOpenJobId(null)}
                onChanged={refreshJobsAndAnalytics}
                notify={notify}
              />
            </Suspense>
          </ErrorBoundary>
        )}

        {toast && (
          <div
            className={`toast ${toast.isError ? 'error' : ''}`}
            role={toast.isError ? 'alert' : 'status'}
            aria-live={toast.isError ? 'assertive' : 'polite'}
          >
            {toast.msg}
          </div>
        )}
      </div>
    </SyncProvider>
  );
}
