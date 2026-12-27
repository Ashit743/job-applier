import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';
import type { BackendTaskStatus, OnDemandSyncResult, PruneResult, SyncStepLog, TaskKind } from '../types';

const OPTS_STORAGE_KEY = 'job_applier_sync_opts_v2';
const TOASTED_TASK_KEY = 'job_applier_last_toasted_task_id';
const TOASTED_GEMINI_KEY = 'job_applier_last_toasted_gemini_task_id';
const DISMISSED_TASK_KEY = 'job_applier_dismissed_task_id';
const DISMISSED_GEMINI_KEY = 'job_applier_dismissed_gemini_task_id';

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, val: string | null): void {
  try {
    if (val === null) localStorage.removeItem(key);
    else localStorage.setItem(key, val);
  } catch {
    // ignore storage errors
  }
}

interface SyncOptions {
  includeAts: boolean;
  includeWeeklyBoards: boolean;
  includeEnterprise: boolean;
  includeEnrich: boolean;
  includeQueries: boolean;
  includeGmail: boolean;
  includeAi: boolean;
  aiLimit: number;
  pruneStale: boolean;
  maxAgeDays: number;
  filterByProfile: boolean;
}

const DEFAULT_OPTS: SyncOptions = {
  includeAts: true,
  includeWeeklyBoards: false,
  includeEnterprise: true,
  includeEnrich: true,
  includeQueries: false,
  includeGmail: true,
  includeAi: true,
  aiLimit: 10,
  pruneStale: true,
  maxAgeDays: 21,
  filterByProfile: true,
};

const IDLE_TASK: BackendTaskStatus = {
  task_id: null,
  kind: '',
  title: '',
  status: 'idle',
  phase: '',
  done: 0,
  total: 0,
  current_label: '',
  logs: [],
  summary: null,
  error: '',
  started_at: null,
  finished_at: null,
  cancel_requested: false,
};

interface SyncContextValue {
  task: BackendTaskStatus;
  running: boolean;
  runningKind: TaskKind;
  phase: string;
  doneCount: number;
  totalCount: number;
  currentLabel: string;
  stepLogs: SyncStepLog[];
  summary: OnDemandSyncResult | null;
  pruneSummary: PruneResult | null;
  errorsOnly: boolean;
  setErrorsOnly: (v: boolean) => void;
  options: SyncOptions;
  setOptions: React.Dispatch<React.SetStateAction<SyncOptions>>;
  setIncludeQueries: (include: boolean) => void;
  syncFreeModeFromConfig: (freeMode: boolean) => void;
  refreshTick: number;
  pollNow: () => Promise<BackendTaskStatus | null>;
  startSync: (geminiConfigured: boolean) => Promise<void>;
  startVerifyAi: (limit?: number) => Promise<void>;
  startEnrichThin: (limit?: number, maxJdChars?: number) => Promise<void>;
  startPrune: (maxAgeDays?: number) => Promise<void>;
  startSyncAll: (filterByProfile?: boolean) => Promise<void>;
  startRunQueries: (queryId?: number) => Promise<void>;
  startReclassify: () => Promise<void>;
  startPurgeMismatches: () => Promise<void>;
  startGmailSync: () => Promise<void>;
  startResolveAlerts: (maxJobs?: number, maxNewProbes?: number) => Promise<void>;
  cancelSync: () => Promise<void>;
  clearLogs: () => Promise<void>;
  // Dedicated independent Gemini AI verification task state (never collides with sync!)
  geminiTask: BackendTaskStatus;
  geminiRunning: boolean;
  pollGeminiNow: () => Promise<BackendTaskStatus | null>;
  cancelGeminiVerify: () => Promise<void>;
  clearGeminiLogs: () => Promise<void>;
}

const SyncContext = createContext<SyncContextValue | null>(null);

function formatCompletionToast(t: BackendTaskStatus): { msg: string; isError: boolean } {
  if (t.status === 'failed') {
    return { msg: `${t.title || 'Job'} failed: ${t.error || 'Unknown error'}`, isError: true };
  }
  if (t.status === 'cancelled') {
    return { msg: `${t.title || 'Job'} cancelled. Completed steps were saved.`, isError: false };
  }
  const s = (t.summary || {}) as Record<string, unknown>;
  if (t.kind === 'on_demand_sync') {
    const errs = Array.isArray(s.errors) ? s.errors.length : 0;
    return {
      msg: `Sync done: +${s.added ?? 0} new (first-seen), ${s.merged ?? 0} merged (updated existing/deduped), ${s.deleted_total ?? 0} removed, ${s.ai_verified ?? 0} AI-verified (${errs} errors).`,
      isError: errs > 0 && Number(s.added || 0) === 0,
    };
  }
  if (t.kind === 'verify_ai') {
    const errs = Array.isArray(s.errors) ? s.errors.length : 0;
    const rem = Number(s.remaining_unverified ?? 0);
    return {
      msg: `Gemini verified ${s.verified ?? 0} JD(s), flagged ${s.flagged_mismatch ?? 0} mismatch(es)${rem > 0 ? ` · ${rem} left (click Verify All to continue)` : ' · queue complete!'}${errs ? ` (${errs} error(s))` : ''}`,
      isError: errs > 0 && Number(s.verified || 0) === 0,
    };
  }
  if (t.kind === 'enrich_thin') {
    return {
      msg: `Enriched ${s.enriched ?? 0}/${s.checked ?? 0} thin JD(s)${s.marked_dead ? `, ${s.marked_dead} dead 404s closed` : ''}.`,
      isError: false,
    };
  }
  if (t.kind === 'prune') {
    return {
      msg: `Cleaned ${s.deleted_total ?? 0} job(s) (inactive: ${s.deleted_inactive ?? 0}, expired: ${s.deleted_expired ?? 0}, old: ${s.deleted_old ?? 0}).`,
      isError: false,
    };
  }
  if (t.kind === 'sync_all') {
    return {
      msg: `Synced ${s.ats_boards_synced ?? 0} ATS board(s): +${s.added ?? 0} new, ${s.merged ?? 0} merged, ${s.deleted_total ?? 0} closed.`,
      isError: false,
    };
  }
  if (t.kind === 'run_queries') {
    const errs = Array.isArray(s.errors) ? s.errors.length : 0;
    return {
      msg: `Ran ${s.queries_run ?? 0} query(s): +${s.added ?? 0} new, ${s.merged ?? 0} merged${errs ? ` (${errs} error(s))` : ''}.`,
      isError: errs > 0 && Number(s.added || 0) === 0,
    };
  }
  if (t.kind === 'reclassify') {
    return { msg: `Reclassified & re-scored ${s.reclassified ?? 0} job(s).`, isError: false };
  }
  if (t.kind === 'purge_mismatches') {
    const kept = Number(s.kept_go_roles || 0);
    return {
      msg: `Purged ${s.deleted_mismatches ?? 0} AI mismatch row(s)${kept ? ` (kept ${kept} Go Future Track role(s))` : ''}.`,
      isError: false,
    };
  }
  if (t.kind === 'gmail_sync') {
    const resolved = (s.resolved || {}) as Record<string, unknown>;
    const upg = Number(resolved.upgraded_jobs_count || 0);
    const addedBoards = Array.isArray(resolved.auto_added_boards) ? resolved.auto_added_boards.length : 0;
    const extra = upg || addedBoards ? ` · ${upg} upgraded, ${addedBoards} new ATS board(s)` : '';
    return {
      msg: s.error
        ? `Gmail sync error: ${String(s.error)}`
        : `Gmail JobAlerts: checked ${s.emails_checked ?? 0} email(s), +${s.added ?? 0} new, ${s.merged ?? 0} merged${extra}.`,
      isError: Boolean(s.error),
    };
  }
  if (t.kind === 'resolve_alerts') {
    const addedBoards = Array.isArray(s.auto_added_boards) ? s.auto_added_boards.length : 0;
    return {
      msg: `Alert resolver: checked ${s.checked_alerts ?? 0}, ${s.upgraded_jobs_count ?? 0} upgraded to official JD, ${addedBoards} new ATS board(s), ${s.skipped_service ?? 0} service skipped.`,
      isError: false,
    };
  }
  return { msg: `${t.title || 'Job'} finished.`, isError: false };
}

export function SyncProvider({
  onDataChanged,
  onJobsTick,
  notify,
  children,
}: {
  onDataChanged: () => void | Promise<void>;
  onJobsTick?: () => void | Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
  children: React.ReactNode;
}) {
  const [options, setOptions] = useState<SyncOptions>(() => {
    try {
      const raw = localStorage.getItem(OPTS_STORAGE_KEY);
      if (raw) return { ...DEFAULT_OPTS, ...JSON.parse(raw) };
    } catch {
      // ignore storage errors
    }
    return DEFAULT_OPTS;
  });
  const [task, setTask] = useState<BackendTaskStatus>(IDLE_TASK);
  const [geminiTask, setGeminiTask] = useState<BackendTaskStatus>(IDLE_TASK);
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const [sseConnected, setSseConnected] = useState(false);

  const pollInFlightRef = useRef(false);
  const geminiPollInFlightRef = useRef(false);
  const taskSeqRef = useRef(0);
  const geminiSeqRef = useRef(0);
  const startingRef = useRef(false);
  const geminiStartingRef = useRef(false);
  const onJobsTickRef = useRef(onJobsTick);
  onJobsTickRef.current = onJobsTick;
  const prevStatusRef = useRef<string>('idle');
  const prevTaskIdRef = useRef<string | null>(null);
  const prevGeminiStatusRef = useRef<string>('idle');
  const prevGeminiTaskIdRef = useRef<string | null>(null);
  const hydratedTaskRef = useRef(false);
  const hydratedGeminiRef = useRef(false);
  const onDataChangedRef = useRef(onDataChanged);
  const notifyRef = useRef(notify);
  onDataChangedRef.current = onDataChanged;
  notifyRef.current = notify;

  useEffect(() => {
    try {
      localStorage.setItem(OPTS_STORAGE_KEY, JSON.stringify(options));
    } catch {
      // ignore quota errors
    }
  }, [options]);

  const applyGeminiSnapshot = useCallback(async (snap: BackendTaskStatus): Promise<BackendTaskStatus> => {
    const prevStatus = prevGeminiStatusRef.current;
    const prevTaskId = prevGeminiTaskIdRef.current;
    const isTerminal = snap.status !== 'running' && snap.status !== 'idle' && snap.task_id !== null;
    if (isTerminal && snap.task_id && readStorage(DISMISSED_GEMINI_KEY) === snap.task_id) {
      prevGeminiStatusRef.current = 'idle';
      prevGeminiTaskIdRef.current = null;
      setGeminiTask(IDLE_TASK);
      return IDLE_TASK;
    }
    prevGeminiStatusRef.current = snap.status;
    prevGeminiTaskIdRef.current = snap.task_id;
    setGeminiTask(snap);

    const isInitialMountPoll = !hydratedGeminiRef.current;
    hydratedGeminiRef.current = true;
    const lastToasted = readStorage(TOASTED_GEMINI_KEY);
    if (isInitialMountPoll && isTerminal && !lastToasted) {
      writeStorage(TOASTED_GEMINI_KEY, String(snap.task_id));
      return snap;
    }
    const finishedNow =
      isTerminal &&
      ((prevStatus === 'running' && (prevTaskId === snap.task_id || prevTaskId === null)) ||
        (lastToasted !== snap.task_id && prevStatus === 'idle'));
    if (finishedNow) {
      try {
        localStorage.setItem(TOASTED_GEMINI_KEY, String(snap.task_id));
      } catch {
        // ignore storage errors
      }
      const { msg, isError } = formatCompletionToast(snap);
      notifyRef.current(msg, isError);
      setRefreshTick((n) => n + 1);
      await onDataChangedRef.current();
    }
    return snap;
  }, []);

  const pollGeminiNow = useCallback(async (): Promise<BackendTaskStatus | null> => {
    if (geminiPollInFlightRef.current) return null;
    geminiPollInFlightRef.current = true;
    const mySeq = ++geminiSeqRef.current;
    try {
      const snap = await api.getGeminiTaskStatus();
      if (mySeq !== geminiSeqRef.current) return null;
      return await applyGeminiSnapshot(snap);
    } catch {
      return null;
    } finally {
      geminiPollInFlightRef.current = false;
    }
  }, [applyGeminiSnapshot]);

  const applyTaskSnapshot = useCallback(
    async (snap: BackendTaskStatus, { checkGemini = true }: { checkGemini?: boolean } = {}): Promise<BackendTaskStatus> => {
      const prevStatus = prevStatusRef.current;
      const prevTaskId = prevTaskIdRef.current;
      const isTerminal = snap.status !== 'running' && snap.status !== 'idle' && snap.task_id !== null;
      if (isTerminal && snap.task_id && readStorage(DISMISSED_TASK_KEY) === snap.task_id) {
        prevStatusRef.current = 'idle';
        prevTaskIdRef.current = null;
        setTask(IDLE_TASK);
        return IDLE_TASK;
      }
      prevStatusRef.current = snap.status;
      prevTaskIdRef.current = snap.task_id;
      setTask(snap);

      // Fire ONE clean refresh + toast even if completion happened during an F5 reload window!
      const isInitialMountPoll = !hydratedTaskRef.current;
      hydratedTaskRef.current = true;
      const lastToasted = readStorage(TOASTED_TASK_KEY);
      if (isInitialMountPoll && isTerminal && !lastToasted) {
        writeStorage(TOASTED_TASK_KEY, String(snap.task_id));
        return snap;
      }
      const finishedNow =
        isTerminal &&
        ((prevStatus === 'running' && (prevTaskId === snap.task_id || prevTaskId === null)) ||
          (lastToasted !== snap.task_id && prevStatus === 'idle'));
      if (finishedNow) {
        try {
          localStorage.setItem(TOASTED_TASK_KEY, String(snap.task_id));
        } catch {
          // ignore storage errors
        }
        const { msg, isError } = formatCompletionToast(snap);
        notifyRef.current(msg, isError);
        setRefreshTick((n) => n + 1);
        // Check if sync/gmail/resolve automatically chained background Gemini verification!
        if (checkGemini) pollGeminiNow();
        await onDataChangedRef.current();
      }
      return snap;
    },
    [pollGeminiNow],
  );

  const pollNow = useCallback(async (): Promise<BackendTaskStatus | null> => {
    if (pollInFlightRef.current) return null;
    pollInFlightRef.current = true;
    const mySeq = ++taskSeqRef.current;
    try {
      const snap = await api.getTaskStatus();
      if (mySeq !== taskSeqRef.current) return null;
      return await applyTaskSnapshot(snap);
    } catch {
      return null;
    } finally {
      pollInFlightRef.current = false;
    }
  }, [applyTaskSnapshot]);

  // Subscribe to backend SSE stream (/api/events); automatically falls back to polling if disconnected.
  useEffect(() => {
    if (typeof EventSource === 'undefined') return;
    let closed = false;
    const es = new EventSource('/api/events?interval_secs=1.0');
    es.onopen = () => {
      if (!closed) setSseConnected(true);
    };
    es.addEventListener('task_snapshot', (evt) => {
      if (closed) return;
      try {
        const data = JSON.parse((evt as MessageEvent).data) as {
          sync?: BackendTaskStatus;
          gemini?: BackendTaskStatus;
        };
        if (data.sync) {
          taskSeqRef.current += 1;
          void applyTaskSnapshot(data.sync, { checkGemini: false });
        }
        if (data.gemini) {
          geminiSeqRef.current += 1;
          void applyGeminiSnapshot(data.gemini);
        }
      } catch {
        // ignore malformed frame
      }
    });
    es.onerror = () => {
      if (!closed) setSseConnected(false);
    };
    return () => {
      closed = true;
      setSseConnected(false);
      es.close();
    };
  }, [applyTaskSnapshot, applyGeminiSnapshot]);

  // Hydrate live backend task state, independent Gemini task state & Free Direct Mode binding on mount.
  useEffect(() => {
    pollNow();
    pollGeminiNow();
    api
      .getConfig()
      .then((cfg) => {
        if (cfg?.runtime && typeof cfg.runtime.default_free_mode === 'boolean') {
          setOptions((o) => ({ ...o, includeQueries: !cfg.runtime.default_free_mode }));
        }
      })
      .catch(() => {
        // Keep local option if config endpoint unavailable
      });
  }, [pollNow, pollGeminiNow]);

  const setIncludeQueries = useCallback((include: boolean) => {
    setOptions((o) => ({
      ...o,
      includeQueries: include,
      ...(include ? {} : { includeAts: true, includeEnterprise: true, includeEnrich: true }),
    }));
    api.updateConfig({ default_free_mode: !include }).catch(() => {
      // UI state remains updated; next save/load retries SQLite sync
    });
  }, []);

  const syncFreeModeFromConfig = useCallback((freeMode: boolean) => {
    setOptions((o) => ({ ...o, includeQueries: !freeMode }));
  }, []);

  // Polling fallback strictly while backend task is running AND SSE is disconnected.
  useEffect(() => {
    if (task.status !== 'running' || sseConnected) return;
    const id = window.setInterval(() => {
      pollNow();
    }, 1200);
    return () => window.clearInterval(id);
  }, [task.status, sseConnected, pollNow]);

  // Independent poll fallback for Gemini AI verification + periodic jobs list refresh while verdicts land!
  useEffect(() => {
    if (geminiTask.status !== 'running') return;
    const pollId = !sseConnected
      ? window.setInterval(() => {
          pollGeminiNow();
        }, 1500)
      : null;
    const jobRefresh = window.setInterval(() => {
      if (onJobsTickRef.current) {
        onJobsTickRef.current();
      } else {
        onDataChangedRef.current();
      }
    }, 8000);
    return () => {
      if (pollId !== null) window.clearInterval(pollId);
      window.clearInterval(jobRefresh);
    };
  }, [geminiTask.status, sseConnected, pollGeminiNow]);

  const launch = useCallback(
    async (starter: () => Promise<BackendTaskStatus>) => {
      if (startingRef.current) return;
      startingRef.current = true;
      taskSeqRef.current += 1;
      try {
        const snap = await starter();
        taskSeqRef.current += 1;
        prevStatusRef.current = snap.status;
        prevTaskIdRef.current = snap.task_id;
        setTask(snap);
        setErrorsOnly(false);
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Failed to start job';
        notifyRef.current(msg, true);
        await pollNow();
      } finally {
        startingRef.current = false;
      }
    },
    [pollNow],
  );

  const startSync = useCallback(
    async (geminiConfigured: boolean) => {
      await launch(() =>
        api.startOnDemandSyncTask({
          include_ats: options.includeAts,
          include_weekly_boards: options.includeWeeklyBoards,
          include_enterprise: options.includeEnterprise,
          include_enrich: options.includeEnrich,
          include_queries: options.includeQueries,
          include_gmail: options.includeGmail,
          include_ai_verify: options.includeAi && geminiConfigured,
          ai_verify_limit: options.aiLimit,
          filter_by_profile: options.filterByProfile,
          prune_stale: options.pruneStale,
          max_age_days: options.maxAgeDays,
        }),
      );
    },
    [launch, options],
  );

  const startVerifyAi = useCallback(async (limit = 0) => {
    if (geminiStartingRef.current) return;
    geminiStartingRef.current = true;
    geminiSeqRef.current += 1;
    try {
      const snap = await api.startGeminiTask(limit);
      geminiSeqRef.current += 1;
      prevGeminiStatusRef.current = snap.status;
      prevGeminiTaskIdRef.current = snap.task_id;
      setGeminiTask(snap);
    } catch (err) {
      notifyRef.current(err instanceof Error ? err.message : 'Failed to start Gemini verifier', true);
      await pollGeminiNow();
    } finally {
      geminiStartingRef.current = false;
    }
  }, [pollGeminiNow]);

  const cancelGeminiVerify = useCallback(async () => {
    geminiSeqRef.current += 1;
    try {
      const snap = await api.cancelGeminiTask();
      setGeminiTask(snap);
    } catch {
      // ignore
    }
  }, []);

  const clearGeminiLogs = useCallback(async () => {
    geminiSeqRef.current += 1;
    const currentId = prevGeminiTaskIdRef.current || geminiTask.task_id;
    if (geminiTask.status === 'running') return;
    // Optimistically dismiss immediately so slow/pending API calls never lock the close button.
    if (currentId) writeStorage(DISMISSED_GEMINI_KEY, currentId);
    writeStorage(TOASTED_GEMINI_KEY, null);
    prevGeminiStatusRef.current = 'idle';
    prevGeminiTaskIdRef.current = null;
    setGeminiTask(IDLE_TASK);
    try {
      const snap = await api.clearGeminiTaskLogs();
      if (snap.status === 'running') {
        prevGeminiStatusRef.current = snap.status;
        prevGeminiTaskIdRef.current = snap.task_id;
        setGeminiTask(snap);
      }
    } catch {
      // Already dismissed optimistically; DISMISSED_GEMINI_KEY prevents polling from resurrecting it.
    }
  }, [geminiTask.status, geminiTask.task_id]);
  const startEnrichThin = useCallback(
    async (limit = 25, maxJdChars = 1000) => launch(() => api.startEnrichThinTask(limit, maxJdChars)),
    [launch],
  );
  const startPrune = useCallback(
    async (maxAgeDays?: number) => launch(() => api.startPruneTask(maxAgeDays ?? options.maxAgeDays)),
    [launch, options.maxAgeDays],
  );
  const startSyncAll = useCallback(
    async (filterByProfile = true) => launch(() => api.startSyncAllTask(filterByProfile)),
    [launch],
  );
  const startRunQueries = useCallback(
    async (queryId?: number) => launch(() => api.startRunQueriesTask(queryId)),
    [launch],
  );
  const startReclassify = useCallback(async () => launch(() => api.startReclassifyTask()), [launch]);
  const startPurgeMismatches = useCallback(
    async () => launch(() => api.startPurgeMismatchesTask()),
    [launch],
  );
  const startGmailSync = useCallback(
    async () => launch(() => api.startGmailSyncTask()),
    [launch],
  );
  const startResolveAlerts = useCallback(
    async (maxJobs = 20, maxNewProbes = 12) =>
      launch(() => api.startResolveAlertsTask(maxJobs, maxNewProbes)),
    [launch],
  );

  const cancelSync = useCallback(async () => {
    taskSeqRef.current += 1;
    try {
      const snap = await api.cancelTask();
      setTask(snap);
    } catch {
      // ignore
    }
  }, []);

  const clearLogs = useCallback(async () => {
    taskSeqRef.current += 1;
    const currentId = prevTaskIdRef.current || task.task_id;
    if (task.status === 'running') return;
    if (currentId) writeStorage(DISMISSED_TASK_KEY, currentId);
    writeStorage(TOASTED_TASK_KEY, null);
    prevStatusRef.current = 'idle';
    prevTaskIdRef.current = null;
    setTask(IDLE_TASK);
    try {
      const snap = await api.clearTaskLogs();
      if (snap.status === 'running') {
        prevStatusRef.current = snap.status;
        prevTaskIdRef.current = snap.task_id;
        setTask(snap);
      }
    } catch {
      // Already dismissed optimistically.
    }
  }, [task.status, task.task_id]);

  const running = task.status === 'running';
  const geminiRunning = geminiTask.status === 'running';
  const summary = useMemo(
    () =>
      task.kind === 'on_demand_sync' && task.summary
        ? (task.summary as unknown as OnDemandSyncResult)
        : null,
    [task.kind, task.summary],
  );
  const pruneSummary = useMemo(
    () => (task.kind === 'prune' && task.summary ? (task.summary as unknown as PruneResult) : null),
    [task.kind, task.summary],
  );
  const stepLogs = useMemo(() => task.logs || [], [task.logs]);

  const contextValue = useMemo<SyncContextValue>(
    () => ({
      task,
      running,
      runningKind: running ? task.kind : '',
      phase: task.phase,
      doneCount: task.done,
      totalCount: task.total,
      currentLabel: task.current_label,
      stepLogs,
      summary,
      pruneSummary,
      errorsOnly,
      setErrorsOnly,
      options,
      setOptions,
      setIncludeQueries,
      syncFreeModeFromConfig,
      refreshTick,
      pollNow,
      startSync,
      startVerifyAi,
      startEnrichThin,
      startPrune,
      startSyncAll,
      startRunQueries,
      startReclassify,
      startPurgeMismatches,
      startGmailSync,
      startResolveAlerts,
      cancelSync,
      clearLogs,
      geminiTask,
      geminiRunning,
      pollGeminiNow,
      cancelGeminiVerify,
      clearGeminiLogs,
    }),
    [
      task,
      running,
      stepLogs,
      summary,
      pruneSummary,
      errorsOnly,
      options,
      setIncludeQueries,
      syncFreeModeFromConfig,
      refreshTick,
      pollNow,
      startSync,
      startVerifyAi,
      startEnrichThin,
      startPrune,
      startSyncAll,
      startRunQueries,
      startReclassify,
      startPurgeMismatches,
      startGmailSync,
      startResolveAlerts,
      cancelSync,
      clearLogs,
      geminiTask,
      geminiRunning,
      pollGeminiNow,
      cancelGeminiVerify,
      clearGeminiLogs,
    ],
  );

  return <SyncContext.Provider value={contextValue}>{children}</SyncContext.Provider>;
}

export function useSync() {
  const ctx = useContext(SyncContext);
  if (!ctx) throw new Error('useSync must be used inside SyncProvider');
  return ctx;
}
