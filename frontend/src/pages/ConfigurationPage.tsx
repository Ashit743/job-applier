import { useCallback, useEffect, useId, useMemo, useState } from 'react';
import { Ban, ChevronDown, ChevronRight, Filter, Mail, Plus, RefreshCw, RotateCcw, ShieldCheck, SlidersHorizontal, Trash2, X } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import type { AppConfigResponse, GmailOAuthStatus, PersonalConfig, RuntimeConfig } from '../types';
import { InlineConfirm } from '../components/InlineConfirm';

export type ConfigSubTab = 'blocklist' | 'regex' | 'rules' | 'quotas';

interface Props {
  subTab?: ConfigSubTab;
  onSubTabChange?: (tab: ConfigSubTab) => void;
  hideSubTabs?: boolean;
  foldRegexIntoRules?: boolean;
  onRefresh: () => void;
  onOpenVault: () => void;
  onOpenCompanies: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

function maskEmailAddress(email: string): string {
  const trimmed = (email || '').trim();
  const atIdx = trimmed.indexOf('@');
  if (atIdx <= 0) return trimmed ? '•••' : '';
  return `${trimmed[0]}***@${trimmed.slice(atIdx + 1)}`;
}

type BlocklistRow = {
  name: string;
  source: 'db' | 'override' | 'builtin';
  precedence: 1 | 2 | 3;
};

const SOURCE_BADGE: Record<string, { label: string; bg: string; fg: string }> = {
  profile_db: { label: 'Profile DB', bg: 'var(--success-soft)', fg: 'var(--success)' },
  config_db: { label: 'Config DB', bg: 'var(--primary-soft)', fg: 'var(--primary-soft-text)' },
  hybrid: { label: 'Hybrid', bg: 'var(--warning-soft)', fg: 'var(--warning)' },
};

const QUOTA_SOURCE_LABEL: Record<string, string> = {
  serpapi_account: 'Live SerpApi /account.json',
  rapidapi_headers: 'RapidAPI headers (SQLite persisted)',
  local_runs_estimate: 'Local SyncRun estimate',
};

type PersonalListKey =
  | 'target_cities'
  | 'primary_skills'
  | 'allowed_backend_skills'
  | 'blocked_competing_stacks'
  | 'future_track_skills'
  | 'jsearch_queries'
  | 'jsearch_target_company_queries'
  | 'bad_apply_domains'
  | 'eng_title_keywords'
  | 'gmail_sender_rules'
  | 'jsearch_exclude_publishers';

const buildListDrafts = (c: PersonalConfig): Record<PersonalListKey, string> => ({
  target_cities: (c.target_cities ?? []).join(', '),
  primary_skills: (c.primary_skills ?? []).join(', '),
  allowed_backend_skills: (c.allowed_backend_skills ?? []).join(', '),
  blocked_competing_stacks: (c.blocked_competing_stacks ?? []).join(', '),
  future_track_skills: (c.future_track_skills ?? []).join(', '),
  jsearch_queries: (c.jsearch_queries ?? []).join('\n'),
  jsearch_target_company_queries: (c.jsearch_target_company_queries ?? []).join('\n'),
  bad_apply_domains: (c.bad_apply_domains ?? []).join(', '),
  eng_title_keywords: (c.eng_title_keywords ?? []).join(', '),
  gmail_sender_rules: (c.gmail_sender_rules ?? []).join(', '),
  jsearch_exclude_publishers: (c.jsearch_exclude_publishers ?? []).join(', '),
});

const parseNumOr = (raw: string, fallback: number): number => {
  if (raw.trim() === '') return fallback;
  const n = Number(raw);
  return Number.isFinite(n) ? n : fallback;
};

const splitLines = (raw: string): string[] =>
  raw.split('\n').map((x) => x.trim()).filter(Boolean);

const splitLinesOrComma = (raw: string): string[] =>
  raw.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean);

export function ConfigurationPage({
  subTab: controlledSubTab,
  onSubTabChange,
  hideSubTabs = false,
  foldRegexIntoRules = false,
  onRefresh,
  onOpenVault,
  onOpenCompanies,
  notify,
}: Props) {
  const idPrefix = useId();
  const sync = useSync();
  const [localSubTab, setLocalSubTab] = useState<ConfigSubTab>('blocklist');
  const subTab = controlledSubTab ?? localSubTab;
  const setSubTab = (tab: ConfigSubTab) => {
    setLocalSubTab(tab);
    onSubTabChange?.(tab);
  };
  const [cfg, setCfg] = useState<AppConfigResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const [newBlocked, setNewBlocked] = useState('');
  const [blockSearch, setBlockSearch] = useState('');
  const [blockScope, setBlockScope] = useState<'all' | 'db' | 'override' | 'builtin'>('all');
  const [unifiedBlockLimit, setUnifiedBlockLimit] = useState(80);
  const [newSignal, setNewSignal] = useState('');
  const [runtimeDraft, setRuntimeDraft] = useState<RuntimeConfig | null>(null);
  const [personalDraft, setPersonalDraft] = useState<PersonalConfig | null>(null);
  const [personalListDrafts, setPersonalListDrafts] = useState<Record<PersonalListKey, string> | null>(null);
  const [personalBusy, setPersonalBusy] = useState(false);
  const [probingJs, setProbingJs] = useState(false);
  const [regexDisclosureOpen, setRegexDisclosureOpen] = useState(subTab === 'regex');

  useEffect(() => {
    if (subTab === 'regex') setRegexDisclosureOpen(true);
  }, [subTab]);

  // Regex rules tab state
  const [rxScope, setRxScope] = useState<'title' | 'jd'>('title');
  const [rxPattern, setRxPattern] = useState('');
  const [rxLabel, setRxLabel] = useState('');
  const [rxSearch, setRxSearch] = useState('');
  const [rxTestTitle, setRxTestTitle] = useState('');
  const [rxTestJd, setRxTestJd] = useState('');
  const [rxTestResult, setRxTestResult] = useState<{ title_matched: boolean; title_reason: string; jd_matched: boolean; jd_reason: string } | null>(null);

  // Sprint 4: Read-only Gmail OAuth state
  const [gmail, setGmail] = useState<GmailOAuthStatus | null>(null);
  const [gmailLabelDraft, setGmailLabelDraft] = useState('JobAlerts');
  const [gmailDaysDraft, setGmailDaysDraft] = useState(7);
  const [gmailBusy, setGmailBusy] = useState(false);
  const [showGmailEmail, setShowGmailEmail] = useState(false);

  const loadConfig = useCallback(async () => {
    setLoading(true);
    try {
      const [data, gm, pcfg] = await Promise.all([
        api.getConfig(),
        api.getGmailStatus().catch(() => null),
        api.getPersonalConfig().catch(() => null),
      ]);
      setCfg(data);
      setRuntimeDraft(data.runtime);
      if (pcfg?.config) {
        setPersonalDraft(pcfg.config);
        setPersonalListDrafts(buildListDrafts(pcfg.config));
      }
      if (gm) {
        setGmail(gm);
        setGmailLabelDraft(gm.label);
        setGmailDaysDraft(gm.lookback_days);
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to load configuration', true);
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    loadConfig();
  }, [loadConfig]);

  const handleAddBlocked = async (e: React.FormEvent) => {
    e.preventDefault();
    const list = newBlocked
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    if (list.length === 0) return;
    setBusy(true);
    try {
      const res = await api.addBlockedCompanies(list);
      setCfg(res);
      setNewBlocked('');
      notify(
        `Added ${res.added?.length ?? list.length} blocked rule(s). Re-scored ${res.reclassification?.rescored ?? 0} job(s) (${res.reclassification?.service_or_blocked_jobs ?? 0} service/blocked).`,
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
      setCfg(res);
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
      setCfg(res);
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
      setCfg(res);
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
    if (!cfg || !newSignal.trim()) return;
    const next = Array.from(new Set([...cfg.blocklist.custom_service_signals, newSignal.trim().toLowerCase()]));
    setBusy(true);
    try {
      const res = await api.updateConfig({ custom_service_signals: next });
      setCfg(res);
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
    if (!cfg) return;
    const next = cfg.blocklist.custom_service_signals.filter((s) => s !== sig);
    setBusy(true);
    try {
      const res = await api.updateConfig({ custom_service_signals: next });
      setCfg(res);
      notify(`Removed JD signal "${sig}".`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to remove JD signal', true);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveRuntime = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!runtimeDraft) return;
    setBusy(true);
    try {
      const payload = personalDraft
        ? { ...runtimeDraft, hard_max_min_yoe: personalDraft.hard_max_min_yoe }
        : runtimeDraft;
      const res = await api.updateConfig(payload);
      setCfg(res);
      setRuntimeDraft(res.runtime);
      setPersonalDraft((prev) =>
        prev ? { ...prev, hard_max_min_yoe: res.runtime.hard_max_min_yoe } : prev,
      );
      sync.syncFreeModeFromConfig(res.runtime.default_free_mode);
      notify(
        res.reclassification?.rescored
          ? `Configuration saved and re-scored ${res.reclassification.rescored} job(s).`
          : 'Configuration saved.',
      );
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save configuration', true);
    } finally {
      setBusy(false);
    }
  };

  const handleSavePersonal = async (rescore: boolean) => {
    if (!personalDraft || !personalListDrafts) return;
    setPersonalBusy(true);
    try {
      const payload: PersonalConfig = {
        ...personalDraft,
        target_cities: splitLinesOrComma(personalListDrafts.target_cities),
        primary_skills: splitLinesOrComma(personalListDrafts.primary_skills),
        allowed_backend_skills: splitLinesOrComma(personalListDrafts.allowed_backend_skills),
        blocked_competing_stacks: splitLinesOrComma(personalListDrafts.blocked_competing_stacks),
        future_track_skills: splitLinesOrComma(personalListDrafts.future_track_skills),
        jsearch_queries: splitLines(personalListDrafts.jsearch_queries),
        jsearch_target_company_queries: splitLines(personalListDrafts.jsearch_target_company_queries),
        bad_apply_domains: splitLinesOrComma(personalListDrafts.bad_apply_domains),
        eng_title_keywords: splitLinesOrComma(personalListDrafts.eng_title_keywords),
        gmail_sender_rules: splitLinesOrComma(personalListDrafts.gmail_sender_rules),
        jsearch_exclude_publishers: splitLinesOrComma(personalListDrafts.jsearch_exclude_publishers),
      };
      const res = await api.updatePersonalConfig(payload, rescore);
      setPersonalDraft(res.config);
      setPersonalListDrafts(buildListDrafts(res.config));
      await loadConfig();
      notify(
        rescore
          ? `Personal config saved & locally re-scored ${res.reclassification?.rescored ?? 0} job(s) (0 Gemini calls).`
          : 'Personal config saved.',
      );
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save personal config', true);
    } finally {
      setPersonalBusy(false);
    }
  };

  const handleResetPersonalSection = async (section: string) => {
    setPersonalBusy(true);
    try {
      const res = await api.resetPersonalConfig(section, false);
      setPersonalDraft(res.config);
      setPersonalListDrafts(buildListDrafts(res.config));
      await loadConfig();
      notify(`Reset "${section}" section to defaults.`);
    } catch (err) {
      notify(err instanceof Error ? err.message : `Failed to reset ${section}`, true);
    } finally {
      setPersonalBusy(false);
    }
  };

  const updateListDraft = (key: PersonalListKey, value: string) => {
    setPersonalListDrafts((prev) => (prev ? { ...prev, [key]: value } : prev));
  };

  const handleProbeJsearch = async () => {
    setProbingJs(true);
    try {
      const res = await api.probeJsearchQuota();
      if (res.quota) {
        notify(`JSearch quota refreshed: ${res.quota.used} / ${res.quota.limit} used (${res.quota.remaining} left). Probe fetched ${res.fetched} roles.`);
      } else {
        notify(`Probe completed (${res.fetched} roles) but RapidAPI did not return rate-limit headers.`, true);
      }
      await loadConfig();
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'JSearch probe failed', true);
    } finally {
      setProbingJs(false);
    }
  };

  const handleAddRegex = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rxPattern.trim()) return;
    setBusy(true);
    try {
      const res = await api.addRegexRule(rxScope, rxPattern.trim(), rxLabel.trim());
      setCfg(res);
      setRxPattern('');
      setRxLabel('');
      notify(`Saved custom ${rxScope} regex & re-scored ${res.reclassification?.rescored ?? 0} job(s).`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Invalid regex pattern', true);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteRegex = async (scope: 'title' | 'jd', pattern: string) => {
    setBusy(true);
    try {
      const res = await api.deleteRegexRule(scope, pattern);
      setCfg(res);
      notify(`Deleted custom ${scope} regex & re-scored ${res.reclassification?.rescored ?? 0} job(s).`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to delete regex rule', true);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleBuiltinRegex = async (scope: 'title' | 'jd', pattern: string, enabled: boolean) => {
    setBusy(true);
    try {
      const res = await api.toggleBuiltinRegexRule(scope, pattern, enabled);
      setCfg(res);
      notify(`${enabled ? 'Re-enabled' : 'Disabled'} built-in ${scope} rule & re-scored ${res.reclassification?.rescored ?? 0} job(s).`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to toggle regex rule', true);
    } finally {
      setBusy(false);
    }
  };

  const handleTestRegex = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await api.testRegexRule(rxTestTitle, rxTestJd);
      setRxTestResult(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Regex test failed', true);
    }
  };

  const handleSaveGmailSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setGmailBusy(true);
    try {
      const gm = await api.updateGmailSettings({ label: gmailLabelDraft.trim(), lookback_days: gmailDaysDraft });
      setGmail(gm);
      notify(`Saved Gmail label "${gm.label}" (${gm.lookback_days}d lookback).`);
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save Gmail settings', true);
    } finally {
      setGmailBusy(false);
    }
  };

  const q = blockSearch.trim().toLowerCase();
  const unifiedBlockRows = useMemo<BlocklistRow[]>(() => {
    if (!cfg) return [];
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

  if (loading && !cfg) {
    return <div className="card muted">Loading configuration...</div>;
  }
  if (!cfg) {
    return <div className="card empty-state">Could not load configuration.</div>;
  }

  const totalRegexCount =
    (cfg.regex_rules?.custom_title_rules.length ?? 0) +
    (cfg.regex_rules?.custom_jd_rules.length ?? 0) +
    (cfg.regex_rules?.builtin_title_rules.length ?? 0) +
    (cfg.regex_rules?.builtin_jd_rules.length ?? 0);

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

  const renderRegexRulesContent = () => {
    if (!cfg.regex_rules) return null;
    const rr = cfg.regex_rules;
    const rxQ = rxSearch.trim().toLowerCase();
    const disabledT = new Set(rr.disabled_builtin_title_regexes);
    const disabledJ = new Set(rr.disabled_builtin_jd_regexes);
    const builtinT = rr.builtin_title_rules.filter((r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ));
    const builtinJ = rr.builtin_jd_rules.filter((r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ));
    const disabledBadgeStyle = {
      marginLeft: 6,
      background: 'var(--surface-alt)',
      color: 'var(--text-muted)',
      border: '1px solid var(--border-strong)',
      fontSize: 10.5,
      fontWeight: 600,
    } as const;
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        <form className="card" onSubmit={handleTestRegex}>
          <h3 className="card-title">Live Dry-Run Regex Tester</h3>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={`${idPrefix}-rx-test-title`}>Sample Job Title</label>
              <input
                id={`${idPrefix}-rx-test-title`}
                placeholder="e.g. Java Full Stack Developer - Manager"
                value={rxTestTitle}
                onChange={(e) => setRxTestTitle(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-rx-test-jd`}>Sample JD Snippet (optional)</label>
              <input
                id={`${idPrefix}-rx-test-jd`}
                placeholder="e.g. Experience with AUTOSAR or Salesforce Apex"
                value={rxTestJd}
                onChange={(e) => setRxTestJd(e.target.value)}
              />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
            <button type="submit" className="btn btn-sm" style={{ minHeight: 28 }}>Test Against Active Rules</button>
            {rxTestResult && (
              <span className="muted" style={{ fontSize: 12.5 }}>
                Title: <strong style={{ color: rxTestResult.title_matched ? 'var(--danger)' : 'var(--success)' }}>
                  {rxTestResult.title_matched ? `REJECT (${rxTestResult.title_reason})` : 'PASS'}
                </strong>
                {' · '}
                Title+JD: <strong style={{ color: rxTestResult.jd_matched ? 'var(--danger)' : 'var(--success)' }}>
                  {rxTestResult.jd_matched ? `REJECT (${rxTestResult.jd_reason})` : 'PASS'}
                </strong>
              </span>
            )}
          </div>
        </form>

        <form className="card" onSubmit={handleAddRegex}>
          <h3 className="card-title">Add Custom Regex Disqualifier (SQLite persisted, auto re-scores)</h3>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={`${idPrefix}-rx-scope`}>Scope</label>
              <select id={`${idPrefix}-rx-scope`} value={rxScope} onChange={(e) => setRxScope(e.target.value as 'title' | 'jd')}>
                <option value="title">Title Regex</option>
                <option value="jd">JD Requirements Body Regex</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-rx-pattern`}>Regex Pattern (case-insensitive) *</label>
              <input
                id={`${idPrefix}-rx-pattern`}
                required
                placeholder={rxScope === 'title' ? 'e.g. \\bblockchain\\b|\\bweb3\\b' : 'e.g. \\bcobol\\b|\\bmainframe\\b'}
                value={rxPattern}
                onChange={(e) => setRxPattern(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-rx-label`}>Human Label</label>
              <input
                id={`${idPrefix}-rx-label`}
                placeholder="e.g. Web3 / Blockchain role"
                value={rxLabel}
                onChange={(e) => setRxLabel(e.target.value)}
              />
            </div>
          </div>
          <div style={{ marginTop: 10 }}>
            <button type="submit" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} disabled={busy || !rxPattern.trim()}>
              <Plus size={14} /> Add Regex &amp; Re-score
            </button>
          </div>
        </form>

        {(rr.custom_title_rules.length > 0 || rr.custom_jd_rules.length > 0) && (
          <div className="card">
            <h3 className="card-title">Your Custom Regex Rules ({rr.custom_title_rules.length + rr.custom_jd_rules.length})</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {rr.custom_title_rules.map((r) => (
                <div key={`ct-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8 }}>
                  <div style={{ minWidth: 0 }}>
                    <span className="badge" style={{ marginRight: 6, background: 'var(--primary-soft)', color: 'var(--primary-soft-text)' }}>title</span>
                    <strong>{r.label}</strong> <code className="muted" style={{ marginLeft: 6, fontSize: 11.5 }}>{r.pattern}</code>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy}
                    aria-label={`Delete custom title regex ${r.label}`}
                    title={`Delete ${r.label}`}
                    onClick={() => void handleDeleteRegex('title', r.pattern)}
                    style={{ color: 'var(--danger)', minWidth: 28, minHeight: 28, padding: '0 6px' }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
              {rr.custom_jd_rules.map((r) => (
                <div key={`cj-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8 }}>
                  <div style={{ minWidth: 0 }}>
                    <span className="badge" style={{ marginRight: 6, background: 'var(--warning-soft)', color: 'var(--warning)' }}>jd</span>
                    <strong>{r.label}</strong> <code className="muted" style={{ marginLeft: 6, fontSize: 11.5 }}>{r.pattern}</code>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    disabled={busy}
                    aria-label={`Delete custom JD regex ${r.label}`}
                    title={`Delete ${r.label}`}
                    onClick={() => void handleDeleteRegex('jd', r.pattern)}
                    style={{ color: 'var(--danger)', minWidth: 28, minHeight: 28, padding: '0 6px' }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
            <h3 className="card-title" style={{ margin: 0 }}>Built-in Title &amp; JD Rules (Toggle without editing code)</h3>
            <input
              type="search"
              aria-label="Filter built-in regex rules"
              style={{ width: 230 }}
              placeholder="Filter rules or patterns..."
              value={rxSearch}
              onChange={(e) => setRxSearch(e.target.value)}
            />
          </div>
          <div style={{ fontWeight: 600, fontSize: 12.5, marginBottom: 6 }}>Title Disqualifiers ({builtinT.length})</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 14, maxHeight: 280, overflowY: 'auto' }}>
            {builtinT.map((r) => {
              const isOff = disabledT.has(r.pattern);
              return (
                <div key={`bt-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8, opacity: isOff ? 0.72 : 1 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontWeight: 500, fontSize: 12.5 }}>
                      {r.label}
                      {isOff && <span className="badge" style={disabledBadgeStyle}>Disabled</span>}
                    </div>
                    <code className="muted" style={{ fontSize: 11, wordBreak: 'break-all' }}>{r.pattern}</code>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    aria-label={`${isOff ? 'Enable' : 'Disable'} title rule ${r.label}`}
                    style={{ minHeight: 28, padding: '0 10px' }}
                    onClick={() => void handleToggleBuiltinRegex('title', r.pattern, isOff)}
                  >
                    {isOff ? 'Enable' : 'Disable'}
                  </button>
                </div>
              );
            })}
          </div>
          <div style={{ fontWeight: 600, fontSize: 12.5, marginBottom: 6 }}>JD Body Disqualifiers ({builtinJ.length})</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 240, overflowY: 'auto' }}>
            {builtinJ.map((r) => {
              const isOff = disabledJ.has(r.pattern);
              return (
                <div key={`bj-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8, opacity: isOff ? 0.72 : 1 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontWeight: 500, fontSize: 12.5 }}>
                      {r.label}
                      {isOff && <span className="badge" style={disabledBadgeStyle}>Disabled</span>}
                    </div>
                    <code className="muted" style={{ fontSize: 11, wordBreak: 'break-all' }}>{r.pattern}</code>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    aria-label={`${isOff ? 'Enable' : 'Disable'} JD rule ${r.label}`}
                    style={{ minHeight: 28, padding: '0 10px' }}
                    onClick={() => void handleToggleBuiltinRegex('jd', r.pattern, isOff)}
                  >
                    {isOff ? 'Enable' : 'Disable'}
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    );
  };

  const showRulesView = subTab === 'rules' || (foldRegexIntoRules && subTab === 'regex');
  const showStandaloneRegex = !foldRegexIntoRules && subTab === 'regex';

  return (
    <div>
      {!hideSubTabs && (
        <>
          <div className="tabs">
            <button className={`tab-btn ${subTab === 'blocklist' ? 'active' : ''}`} onClick={() => setSubTab('blocklist')}>
              <Ban size={14} style={{ marginRight: 6, verticalAlign: -2 }} />
              Blocked Companies ({cfg.blocklist.user_blocked.length + cfg.blocklist.builtin_blocked.length})
            </button>
            <button className={`tab-btn ${subTab === 'quotas' ? 'active' : ''}`} onClick={() => setSubTab('quotas')}>
              <ShieldCheck size={14} style={{ marginRight: 6, verticalAlign: -2 }} />
              Quotas &amp; Gmail
            </button>
            <button className={`tab-btn ${subTab === 'rules' ? 'active' : ''}`} onClick={() => setSubTab('rules')}>
              <SlidersHorizontal size={14} style={{ marginRight: 6, verticalAlign: -2 }} />
              Rules &amp; Profile Sources
            </button>
            <button className={`tab-btn ${subTab === 'regex' ? 'active' : ''}`} onClick={() => setSubTab('regex')}>
              <Filter size={14} style={{ marginRight: 6, verticalAlign: -2 }} />
              Advanced · Regex Rules ({(cfg.regex_rules?.custom_title_rules.length ?? 0) + (cfg.regex_rules?.custom_jd_rules.length ?? 0) + (cfg.regex_rules?.builtin_title_rules.length ?? 0) + (cfg.regex_rules?.builtin_jd_rules.length ?? 0)})
            </button>
          </div>
          <div className="muted" style={{ fontSize: 12, marginBottom: 14 }}>
            Watchlisted target companies are now managed in one place under{' '}
            <button type="button" className="btn-link" onClick={onOpenCompanies}>
              Watchlist &amp; ATS
            </button>
            .
          </div>
        </>
      )}

      {subTab === 'blocklist' && (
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
                <Plus size={14} /> Block &amp; Re-score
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
                onChange={(e) => { setBlockSearch(e.target.value); setUnifiedBlockLimit(80); }}
              />
            </div>

            <div className="quick-pills" role="group" aria-label="Blocklist source filter" style={{ marginBottom: 12 }}>
              {([
                { id: 'all', label: `All (${unifiedBlockRows.length})` },
                { id: 'db', label: `DB Blocked (${cfg.blocklist.user_blocked.length})` },
                { id: 'override', label: `Allowlisted (${cfg.blocklist.unblocked_overrides.length})` },
                { id: 'builtin', label: `Built-in (${cfg.blocklist.builtin_blocked.length})` },
              ] as const).map((pill) => (
                <button
                  key={pill.id}
                  type="button"
                  className={`pill-btn ${blockScope === pill.id ? 'active' : ''}`}
                  aria-pressed={blockScope === pill.id}
                  onClick={() => { setBlockScope(pill.id); setUnifiedBlockLimit(80); }}
                  style={{ minHeight: 28, padding: '4px 11px', fontSize: 12 }}
                >
                  {pill.label}
                </button>
              ))}
            </div>

            {filteredBlockRows.length === 0 ? (
              <div className="muted">No matching entries in the blocklist.</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 420, overflowY: 'auto' }}>
                {filteredBlockRows.slice(0, unifiedBlockLimit).map((row) => {
                  const badgeStyle =
                    row.source === 'db'
                      ? { background: 'var(--danger-soft)', color: 'var(--danger)', border: '1px solid transparent' }
                      : row.source === 'override'
                        ? { background: 'var(--success-soft)', color: 'var(--success)', border: '1px solid transparent' }
                        : { background: 'var(--surface-alt)', color: 'var(--text-muted)', border: '1px solid var(--border)' };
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
                        border: '1px solid var(--border)',
                        borderRadius: 'var(--radius-sm)',
                        background: 'var(--bg)',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flexWrap: 'wrap' }}>
                        <span style={{ fontWeight: 500, fontSize: 13 }}>{row.name}</span>
                        <span className="badge" style={{ ...badgeStyle, fontSize: 10.5, padding: '2px 8px' }}>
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
                            title={`Remove ${row.name} from DB blocklist`}
                            style={{ minWidth: 28, minHeight: 28, padding: '0 8px', color: 'var(--danger)' }}
                          >
                            <X size={13} /> Remove
                          </button>
                        )}
                        {row.source === 'override' && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleRestoreBuiltin(row.name)}
                            disabled={busy}
                            aria-label={`Restore built-in block for ${row.name}`}
                            title={`Restore built-in block for ${row.name}`}
                            style={{ minHeight: 28, padding: '0 9px', fontSize: 11.5 }}
                          >
                            <RotateCcw size={12} /> Restore
                          </button>
                        )}
                        {row.source === 'builtin' && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleUnblockBuiltin(row.name)}
                            disabled={busy}
                            aria-label={`Allow ${row.name} (override built-in rule)`}
                            title={`Allow "${row.name}" (override built-in rule)`}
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
                <Plus size={14} /> Add Signal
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
                      title={`Remove "${sig}"`}
                      onClick={() => void handleRemoveSignal(sig)}
                      style={{ border: 'none', background: 'transparent', color: 'inherit', cursor: 'pointer', minWidth: 28, minHeight: 28, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
                    >
                      <X size={12} />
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
      )}

      {showStandaloneRegex && renderRegexRulesContent()}

      {showRulesView && runtimeDraft && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <form className="card" onSubmit={handleSaveRuntime}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
              <h3 className="card-title" style={{ margin: 0 }}>Editable Runtime Defaults (SQLite)</h3>
              <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={onOpenVault}>
                Profile &amp; Resumes
              </button>
            </div>
            <div className="field-grid">
              <div className="field">
                <label htmlFor={`${idPrefix}-rt-max-yoe`}>Hard Max Min YOE (reject ≥ N yrs)</label>
                {personalDraft ? (
                  <div
                    id={`${idPrefix}-rt-max-yoe`}
                    style={{
                      height: 'var(--control-h)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '0 12px',
                      border: '1px solid var(--border)',
                      borderRadius: 10,
                      background: 'var(--surface-alt)',
                      fontSize: 13,
                      color: 'var(--text-muted)',
                    }}
                  >
                    <strong className="tabular" style={{ color: 'var(--text)' }}>{personalDraft.hard_max_min_yoe} yrs</strong>
                    <span style={{ fontSize: 11.5 }}>Edit in YOE &amp; Seniority Gates below</span>
                  </div>
                ) : (
                  <input
                    id={`${idPrefix}-rt-max-yoe`}
                    type="number"
                    min={2}
                    max={20}
                    value={runtimeDraft.hard_max_min_yoe}
                    onChange={(e) => setRuntimeDraft({ ...runtimeDraft, hard_max_min_yoe: Number(e.target.value) || 7 })}
                  />
                )}
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-rt-max-age`}>Default Sync Max Age (days)</label>
                <input
                  id={`${idPrefix}-rt-max-age`}
                  type="number"
                  min={1}
                  max={180}
                  value={runtimeDraft.default_max_age_days}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_max_age_days: Number(e.target.value) || 21 })}
                />
              </div>
              <div className="field">
                <label htmlFor={`${idPrefix}-rt-ai-limit`}>Default AI Verify Batch Limit</label>
                <input
                  id={`${idPrefix}-rt-ai-limit`}
                  type="number"
                  min={1}
                  max={50}
                  value={runtimeDraft.default_ai_verify_limit}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_ai_verify_limit: Number(e.target.value) || 15 })}
                />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 18, marginTop: 14, flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', minHeight: 28 }}>
                <input
                  type="checkbox"
                  checked={runtimeDraft.default_free_mode}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_free_mode: e.target.checked })}
                />
                Default to Free Direct Mode on sync
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', minHeight: 28 }}>
                <input
                  type="checkbox"
                  checked={runtimeDraft.default_hide_ai_mismatch}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_hide_ai_mismatch: e.target.checked })}
                />
                Hide AI Mismatches by default in Pipeline
              </label>
            </div>
            <div style={{ marginTop: 14 }}>
              <button type="submit" className="btn btn-primary btn-sm" style={{ minHeight: 30 }} disabled={busy}>
                {busy ? 'Saving...' : 'Save Configuration'}
              </button>
            </div>
          </form>

          {personalDraft && personalListDrafts && (
            <div className="card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
                <div>
                  <h3 className="card-title" style={{ margin: 0 }}>Personal Targeting &amp; Sourcing Config (v{personalDraft.schema_version})</h3>
                  <div className="muted" style={{ fontSize: 12 }}>
                    Saved locally under Personal Settings. Security invariants &amp; API secrets stay in your local environment file.
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} disabled={personalBusy} onClick={() => void handleSavePersonal(false)}>
                    Save Personal Config
                  </button>
                  <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} disabled={personalBusy} onClick={() => void handleSavePersonal(true)}>
                    {personalBusy ? 'Saving...' : 'Save & Re-score Locally (0 Gemini)'}
                  </button>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Location &amp; Candidate</strong>
                    <InlineConfirm
                      label={<><RotateCcw size={12} /> Reset Section</>}
                      confirmLabel="Reset"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      disabled={personalBusy}
                      ariaLabel="Reset Location & Candidate section to defaults"
                      onConfirm={() => handleResetPersonalSection('location')}
                    />
                  </div>
                  <div className="field-grid">
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-cities`}>Target Cities (comma-separated)</label>
                      <input id={`${idPrefix}-pc-cities`} value={personalListDrafts.target_cities} onChange={(e) => updateListDraft('target_cities', e.target.value)} />
                    </div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-city-rx`}>Target City Regex</label>
                      <input id={`${idPrefix}-pc-city-rx`} value={personalDraft.target_city_regex} onChange={(e) => setPersonalDraft({ ...personalDraft, target_city_regex: e.target.value })} />
                    </div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-cand-yoe`}>Candidate YOE</label>
                      <input id={`${idPrefix}-pc-cand-yoe`} type="number" step="0.5" min={0} max={30} value={personalDraft.candidate_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, candidate_yoe: parseNumOr(e.target.value, 0) })} />
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 16, marginTop: 8, flexWrap: 'wrap', fontSize: 12.5 }}>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minHeight: 28 }}>
                      <input type="checkbox" checked={personalDraft.allow_remote_india} onChange={(e) => setPersonalDraft({ ...personalDraft, allow_remote_india: e.target.checked })} />
                      Allow Remote India (flagged for review)
                    </label>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minHeight: 28 }}>
                      <input type="checkbox" checked={personalDraft.healthcare_badge_enabled} onChange={(e) => setPersonalDraft({ ...personalDraft, healthcare_badge_enabled: e.target.checked })} />
                      Show Healthcare Edge badge (0 score delta)
                    </label>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>YOE &amp; Seniority Gates</strong>
                    <InlineConfirm
                      label={<><RotateCcw size={12} /> Reset Section</>}
                      confirmLabel="Reset"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      disabled={personalBusy}
                      ariaLabel="Reset YOE & Seniority Gates section to defaults"
                      onConfirm={() => handleResetPersonalSection('yoe')}
                    />
                  </div>
                  <div className="field-grid">
                    <div className="field"><label htmlFor={`${idPrefix}-pc-min-yoe`}>Min YOE</label><input id={`${idPrefix}-pc-min-yoe`} type="number" min={0} max={20} value={personalDraft.min_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, min_yoe: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-ideal-yoe`}>Ideal Max YOE</label><input id={`${idPrefix}-pc-ideal-yoe`} type="number" min={1} max={25} value={personalDraft.ideal_max_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, ideal_max_yoe: Number(e.target.value) || 5 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-stretch-yoe`}>Stretch YOE</label><input id={`${idPrefix}-pc-stretch-yoe`} type="number" min={1} max={25} value={personalDraft.stretch_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, stretch_yoe: Number(e.target.value) || 6 })} /></div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-hard-yoe`}>Hard Reject Min YOE (≥)</label>
                      <input
                        id={`${idPrefix}-pc-hard-yoe`}
                        type="number"
                        min={2}
                        max={25}
                        value={personalDraft.hard_max_min_yoe}
                        onChange={(e) => {
                          const next = Number(e.target.value) || 7;
                          setPersonalDraft({ ...personalDraft, hard_max_min_yoe: next });
                          setRuntimeDraft((prev) => (prev ? { ...prev, hard_max_min_yoe: next } : prev));
                        }}
                      />
                    </div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Tech Stack &amp; Language Gates</strong>
                    <InlineConfirm
                      label={<><RotateCcw size={12} /> Reset Section</>}
                      confirmLabel="Reset"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      disabled={personalBusy}
                      ariaLabel="Reset Tech Stack & Language Gates section to defaults"
                      onConfirm={() => handleResetPersonalSection('stack')}
                    />
                  </div>
                  <div className="field-grid">
                    <div className="field"><label htmlFor={`${idPrefix}-pc-primary`}>Primary Skills</label><input id={`${idPrefix}-pc-primary`} value={personalListDrafts.primary_skills} onChange={(e) => updateListDraft('primary_skills', e.target.value)} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-backend`}>Allowed Backend Skills</label><input id={`${idPrefix}-pc-backend`} value={personalListDrafts.allowed_backend_skills} onChange={(e) => updateListDraft('allowed_backend_skills', e.target.value)} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-blocked-stack`}>Blocked Competing Stacks</label><input id={`${idPrefix}-pc-blocked-stack`} value={personalListDrafts.blocked_competing_stacks} onChange={(e) => updateListDraft('blocked_competing_stacks', e.target.value)} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-future`}>Future Track Skills (protected)</label><input id={`${idPrefix}-pc-future`} value={personalListDrafts.future_track_skills} onChange={(e) => updateListDraft('future_track_skills', e.target.value)} /></div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Comp, Timing &amp; Scoring Knobs</strong>
                    <InlineConfirm
                      label={<><RotateCcw size={12} /> Reset Section</>}
                      confirmLabel="Reset"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      disabled={personalBusy}
                      ariaLabel="Reset Comp, Timing & Scoring Knobs section to defaults"
                      onConfirm={() => handleResetPersonalSection('scoring')}
                    />
                  </div>
                  <div className="field-grid">
                    <div className="field"><label htmlFor={`${idPrefix}-pc-lpa`}>Target Min LPA (₹)</label><input id={`${idPrefix}-pc-lpa`} type="number" min={1} max={500} value={personalDraft.target_min_lpa} onChange={(e) => setPersonalDraft({ ...personalDraft, target_min_lpa: Number(e.target.value) || 25 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-fresh`}>Fresh Window (days)</label><input id={`${idPrefix}-pc-fresh`} type="number" min={1} max={30} value={personalDraft.fresh_days} onChange={(e) => setPersonalDraft({ ...personalDraft, fresh_days: Number(e.target.value) || 3 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-win-start`}>Apply Window IST Start (hr)</label><input id={`${idPrefix}-pc-win-start`} type="number" min={0} max={23} value={personalDraft.apply_window_ist_start} onChange={(e) => setPersonalDraft({ ...personalDraft, apply_window_ist_start: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-win-end`}>Apply Window IST End (hr)</label><input id={`${idPrefix}-pc-win-end`} type="number" min={0} max={23} value={personalDraft.apply_window_ist_end} onChange={(e) => setPersonalDraft({ ...personalDraft, apply_window_ist_end: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-ai-cap`}>AI Mismatch Chance Cap</label><input id={`${idPrefix}-pc-ai-cap`} type="number" min={0} max={100} value={personalDraft.ai_mismatch_score_cap} onChange={(e) => setPersonalDraft({ ...personalDraft, ai_mismatch_score_cap: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-fb`}>Feedback Bound (±)</label><input id={`${idPrefix}-pc-fb`} type="number" min={0} max={30} value={personalDraft.feedback_bound} onChange={(e) => setPersonalDraft({ ...personalDraft, feedback_bound: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-min-jd`}>Min JD Chars for AI</label><input id={`${idPrefix}-pc-min-jd`} type="number" min={100} max={2000} value={personalDraft.min_jd_chars_for_ai} onChange={(e) => setPersonalDraft({ ...personalDraft, min_jd_chars_for_ai: Number(e.target.value) || 300 })} /></div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Sourcing, Additive JSearch &amp; Retention</strong>
                    <InlineConfirm
                      label={<><RotateCcw size={12} /> Reset Section</>}
                      confirmLabel="Reset"
                      cancelLabel="Cancel"
                      variant="ghost"
                      size="sm"
                      disabled={personalBusy}
                      ariaLabel="Reset Sourcing, Additive JSearch & Retention section to defaults"
                      onConfirm={() => handleResetPersonalSection('sourcing')}
                    />
                  </div>
                  <div className="field-grid">
                    <div className="field"><label htmlFor={`${idPrefix}-pc-gmail-lbl`}>Gmail Alert Label</label><input id={`${idPrefix}-pc-gmail-lbl`} value={personalDraft.gmail_alert_label} onChange={(e) => setPersonalDraft({ ...personalDraft, gmail_alert_label: e.target.value })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-gmail-max`}>Gmail Max Messages</label><input id={`${idPrefix}-pc-gmail-max`} type="number" min={10} max={250} value={personalDraft.gmail_max_messages} onChange={(e) => setPersonalDraft({ ...personalDraft, gmail_max_messages: Number(e.target.value) || 100 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-ats-ttl`}>Direct ATS TTL (days)</label><input id={`${idPrefix}-pc-ats-ttl`} type="number" min={7} max={365} value={personalDraft.direct_ats_ttl_days} onChange={(e) => setPersonalDraft({ ...personalDraft, direct_ats_ttl_days: Number(e.target.value) || 60 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-miss-exp`}>Missed Sync Expiry Threshold</label><input id={`${idPrefix}-pc-miss-exp`} type="number" min={1} max={10} value={personalDraft.missed_sync_expire_threshold} onChange={(e) => setPersonalDraft({ ...personalDraft, missed_sync_expire_threshold: Number(e.target.value) || 2 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-raw-ttl`}>Raw Event TTL (days)</label><input id={`${idPrefix}-pc-raw-ttl`} type="number" min={1} max={30} value={personalDraft.raw_event_ttl_days} onChange={(e) => setPersonalDraft({ ...personalDraft, raw_event_ttl_days: Number(e.target.value) || 3 })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-js-buf`}>JSearch Reserve Buffer</label><input id={`${idPrefix}-pc-js-buf`} type="number" min={0} max={500} value={personalDraft.jsearch_reserve_buffer} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_reserve_buffer: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label htmlFor={`${idPrefix}-pc-js-cap`}>JSearch Max Credits / Sync</label><input id={`${idPrefix}-pc-js-cap`} type="number" min={1} max={100} value={personalDraft.jsearch_max_credits_per_sync} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_max_credits_per_sync: Number(e.target.value) || 15 })} /></div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-js-date`}>JSearch Date Posted</label>
                      <select id={`${idPrefix}-pc-js-date`} value={personalDraft.jsearch_date_posted} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_date_posted: e.target.value as PersonalConfig['jsearch_date_posted'] })}>
                        <option value="today">today</option>
                        <option value="3days">3days</option>
                        <option value="week">week</option>
                        <option value="month">month</option>
                        <option value="all">all</option>
                      </select>
                    </div>
                  </div>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 8, fontSize: 12.5, minHeight: 28 }}>
                    <input type="checkbox" checked={personalDraft.jsearch_enabled} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_enabled: e.target.checked })} />
                    Enable additive JSearch auto-paced discovery (SerpApi stays untouched)
                  </label>
                  <div className="field-grid" style={{ marginTop: 8 }}>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-js-q`}>JSearch Rotated Queries (one per line)</label>
                      <textarea id={`${idPrefix}-pc-js-q`} rows={3} value={personalListDrafts.jsearch_queries} onChange={(e) => updateListDraft('jsearch_queries', e.target.value)} />
                    </div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-js-tq`}>JSearch Target Company Queries (one per line)</label>
                      <textarea id={`${idPrefix}-pc-js-tq`} rows={3} value={personalListDrafts.jsearch_target_company_queries} onChange={(e) => updateListDraft('jsearch_target_company_queries', e.target.value)} />
                    </div>
                  </div>
                  <div className="field" style={{ marginTop: 8 }}>
                    <label htmlFor={`${idPrefix}-pc-bad-dom`}>Bad Apply Domains (comma-separated)</label>
                    <input id={`${idPrefix}-pc-bad-dom`} value={personalListDrafts.bad_apply_domains} onChange={(e) => updateListDraft('bad_apply_domains', e.target.value)} />
                  </div>
                  <div className="field-grid" style={{ marginTop: 8 }}>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-eng-kw`}>Engineering Title Keywords (comma-separated)</label>
                      <input id={`${idPrefix}-pc-eng-kw`} value={personalListDrafts.eng_title_keywords} onChange={(e) => updateListDraft('eng_title_keywords', e.target.value)} />
                    </div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-gm-senders`}>Gmail Sender Rules (comma-separated)</label>
                      <input id={`${idPrefix}-pc-gm-senders`} value={personalListDrafts.gmail_sender_rules} onChange={(e) => updateListDraft('gmail_sender_rules', e.target.value)} />
                    </div>
                    <div className="field">
                      <label htmlFor={`${idPrefix}-pc-js-excl`}>JSearch Excluded Publishers (comma-separated)</label>
                      <input id={`${idPrefix}-pc-js-excl`} value={personalListDrafts.jsearch_exclude_publishers} onChange={(e) => updateListDraft('jsearch_exclude_publishers', e.target.value)} />
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {foldRegexIntoRules && cfg.regex_rules && (
            <section
              aria-label="Advanced Regex Rules"
              style={{
                border: '1px solid var(--border)',
                borderRadius: 'var(--radius)',
                background: 'var(--surface)',
                overflow: 'hidden',
              }}
            >
              <button
                type="button"
                aria-expanded={regexDisclosureOpen}
                aria-controls={`${idPrefix}-regex-disclosure-panel`}
                onClick={() => setRegexDisclosureOpen((v) => !v)}
                style={{
                  width: '100%',
                  minHeight: 44,
                  padding: '10px 16px',
                  border: 'none',
                  background: 'transparent',
                  color: 'var(--text)',
                  fontSize: 13.5,
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  textAlign: 'left',
                  cursor: 'pointer',
                }}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                  {regexDisclosureOpen ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                  <Filter size={14} />
                  <span>Regex Rules (Adv)</span>
                  <span className="muted tabular" style={{ fontWeight: 400, fontSize: 12.5 }}>
                    ({totalRegexCount})
                  </span>
                </span>
                <span className="muted" style={{ fontSize: 12, fontWeight: 400 }}>
                  {regexDisclosureOpen ? 'Hide' : 'Expand title & JD disqualifiers'}
                </span>
              </button>
              {regexDisclosureOpen && (
                <div
                  id={`${idPrefix}-regex-disclosure-panel`}
                  style={{ borderTop: '1px solid var(--border)', padding: 16 }}
                >
                  {renderRegexRulesContent()}
                </div>
              )}
            </section>
          )}

          <div className="card">
            <h3 className="card-title">Where Values Come From: Profile &amp; Runtime Config Sources</h3>
            {cfg.catalog_summary && (
              <div className="chip-list" style={{ marginBottom: 12 }}>
                <span className="chip">GCC: {cfg.catalog_summary.gcc}</span>
                <span className="chip">Product: {cfg.catalog_summary.established_product}</span>
                <span className="chip">Service Hints: {cfg.catalog_summary.service_hint}</span>
                <span className="chip">Healthcare: {cfg.catalog_summary.healthcare}</span>
                <span className="chip">Profiles: {cfg.catalog_summary.profile}</span>
                <span className="chip">Aliases: {cfg.catalog_summary.aliases}</span>
                <span className="chip">Auto-learned: {cfg.catalog_summary.auto_learned ?? 0}</span>
              </div>
            )}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Setting / Rule</th>
                    <th>Source</th>
                    <th>Current Behavior</th>
                  </tr>
                </thead>
                <tbody>
                  {cfg.profile_sources.map((row) => {
                    const badge = SOURCE_BADGE[row.source] || SOURCE_BADGE.config_db;
                    return (
                      <tr key={row.area}>
                        <td style={{ fontWeight: 500 }}>{row.area}</td>
                        <td>
                          <span className="badge" style={{ background: badge.bg, color: badge.fg, whiteSpace: 'nowrap' }}>
                            {badge.label}
                          </span>
                        </td>
                        <td className="muted" style={{ fontSize: 12.5 }}>{row.detail}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {subTab === 'quotas' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {gmail && (
            <div className="card">
              {renderQuotaHeader(
                <>
                  <Mail size={15} />
                  <span>Gmail Alert Ingestion (Desktop OAuth · <code>gmail.readonly</code>)</span>
                </>,
                `Zero scraping. Reads only your "${gmail.label}" label and auto-refreshes OAuth silently on startup and sync.`,
                gmail.connected,
                gmail.connected ? 'Configured' : 'Not Configured',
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
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ minHeight: 32 }}
                  disabled={sync.running}
                  onClick={() => sync.startResolveAlerts(25, 12)}
                  title="Filter service companies first, probe public ATS boards for GCC/Product alerts, and upgrade stub JDs to full official postings"
                >
                  Resolve Alert JDs &rarr; Official ATS
                </button>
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
                          await loadConfig();
                        } catch (err) {
                          notify(err instanceof Error ? err.message : 'Indeed backfill failed', true);
                        } finally {
                          setGmailBusy(false);
                        }
                      }}
                      title="Re-scan Indeed alert senders from the last 30 days (bypasses processed cache for Indeed only)"
                    >
                      Backfill Indeed (30d)
                    </button>
                    <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 32 }} disabled={sync.running} onClick={() => sync.startGmailSync()}>
                      Sync JobAlerts Now
                    </button>
                  </>
                )}
              </form>

              <div className="muted" style={{ marginTop: 8, fontSize: 12, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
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
                <span>Processed messages: <strong>{gmail.processed_count}</strong></span>
                {gmail.last_sync_at ? <span>· Last synced: {new Date(gmail.last_sync_at).toLocaleString()}</span> : null}
              </div>
              {gmail.last_error && (
                <div style={{ marginTop: 6, color: 'var(--danger)', fontSize: 12 }}>{gmail.last_error}</div>
              )}
              {!gmail.connected && (
                <div className="muted" style={{ marginTop: 6, fontSize: 12 }}>
                  Run <code>python -m app.services.gmail_sync --auth</code> inside <code>backend/</code> once if the token is missing or revoked; auto-refresh resumes automatically afterwards.
                </div>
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
                    <span>
                      Usage: <strong>{agg.monthly_runs_used}</strong> / {agg.monthly_free_limit ?? '—'}
                    </span>
                    {agg.provider === 'jsearch' && (
                      <>
                        <span>
                          Remaining: <strong>{agg.remaining ?? Math.max(0, (agg.monthly_free_limit ?? 200) - agg.monthly_runs_used)}</strong>
                        </span>
                        <span className="muted" style={{ fontSize: 12 }}>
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
                        title="Makes 1 JSearch request to read RapidAPI's real remaining quota headers and save them in SQLite"
                      >
                        <RefreshCw size={13} className={probingJs ? 'spin' : ''} />
                        {probingJs ? 'Refreshing...' : 'Refresh Quota (1 credit)'}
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
      )}
    </div>
  );
}
