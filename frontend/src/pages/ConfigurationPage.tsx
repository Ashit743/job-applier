import { useCallback, useEffect, useMemo, useState } from 'react';
import { Ban, Filter, Mail, Plus, RefreshCw, RotateCcw, ShieldCheck, SlidersHorizontal, Trash2, X } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import type { AppConfigResponse, GmailOAuthStatus, PersonalConfig, RuntimeConfig } from '../types';

export type ConfigSubTab = 'blocklist' | 'regex' | 'rules' | 'quotas';

interface Props {
  subTab?: ConfigSubTab;
  onSubTabChange?: (tab: ConfigSubTab) => void;
  hideSubTabs?: boolean;
  onRefresh: () => void;
  onOpenVault: () => void;
  onOpenCompanies: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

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
  onRefresh,
  onOpenVault,
  onOpenCompanies,
  notify,
}: Props) {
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
  const [userBlockLimit, setUserBlockLimit] = useState(60);
  const [builtinBlockLimit, setBuiltinBlockLimit] = useState(60);
  const [newSignal, setNewSignal] = useState('');
  const [runtimeDraft, setRuntimeDraft] = useState<RuntimeConfig | null>(null);
  const [personalDraft, setPersonalDraft] = useState<PersonalConfig | null>(null);
  const [personalListDrafts, setPersonalListDrafts] = useState<Record<PersonalListKey, string> | null>(null);
  const [personalBusy, setPersonalBusy] = useState(false);
  const [probingJs, setProbingJs] = useState(false);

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
      const res = await api.updateConfig(runtimeDraft);
      setCfg(res);
      setRuntimeDraft(res.runtime);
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
  const filteredUser = useMemo(
    () => (cfg?.blocklist.user_blocked ?? []).filter((x) => !q || x.toLowerCase().includes(q)),
    [cfg, q],
  );
  const filteredBuiltin = useMemo(
    () => (cfg?.blocklist.builtin_blocked ?? []).filter((x) => !q || x.toLowerCase().includes(q)),
    [cfg, q],
  );

  if (loading && !cfg) {
    return <div className="card muted">Loading configuration...</div>;
  }
  if (!cfg) {
    return <div className="card empty-state">Could not load configuration.</div>;
  }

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
              Companies &amp; ATS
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
                style={{ flex: 1, minWidth: 240 }}
                placeholder="e.g. Infosys, Acme Consulting (comma-separated allowed)"
                value={newBlocked}
                onChange={(e) => setNewBlocked(e.target.value)}
              />
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy || !newBlocked.trim()}>
                <Plus size={14} /> Block &amp; Re-score
              </button>
              <input
                type="search"
                style={{ width: 220 }}
                placeholder="Search blocked list..."
                value={blockSearch}
                onChange={(e) => setBlockSearch(e.target.value)}
              />
            </form>
            <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
              DB blocklist entries always override allowlist rules and flag matching jobs as <code>service</code> (0% match score).
            </div>
          </div>

          <div className="card">
            <h3 className="card-title">Your DB Blocklist ({filteredUser.length} / {cfg.blocklist.user_blocked.length})</h3>
            {filteredUser.length === 0 ? (
              <div className="muted">No matching entries in your DB blocklist.</div>
            ) : (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {filteredUser.slice(0, userBlockLimit).map((name) => (
                  <span
                    key={name}
                    className="badge"
                    style={{
                      background: 'var(--danger-soft)',
                      color: 'var(--danger)',
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 5,
                      padding: '4px 9px',
                    }}
                  >
                    {name}
                    <button
                      type="button"
                      onClick={() => handleRemoveUserBlocked(name)}
                      disabled={busy}
                      title={`Remove ${name} from DB blocklist`}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: 'inherit',
                        cursor: 'pointer',
                        padding: 0,
                        display: 'inline-flex',
                      }}
                    >
                      <X size={12} />
                    </button>
                  </span>
                ))}
              </div>
            )}
            {filteredUser.length > userBlockLimit && (
              <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
                <button type="button" className="btn btn-sm" onClick={() => setUserBlockLimit((n) => n + 60)}>
                  Show 60 more ({filteredUser.length - userBlockLimit} remaining)
                </button>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setUserBlockLimit(filteredUser.length)}>
                  Show all
                </button>
              </div>
            )}
          </div>

          {cfg.blocklist.unblocked_overrides.length > 0 && (
            <div className="card">
              <h3 className="card-title">Allowlisted Built-in Overrides ({cfg.blocklist.unblocked_overrides.length})</h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {cfg.blocklist.unblocked_overrides.map((name) => (
                  <span
                    key={name}
                    className="badge"
                    style={{
                      background: 'var(--success-soft)',
                      color: 'var(--success)',
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 6,
                      padding: '4px 9px',
                    }}
                  >
                    {name}
                    <button
                      type="button"
                      onClick={() => handleRestoreBuiltin(name)}
                      disabled={busy}
                      title={`Restore built-in block for ${name}`}
                      style={{ border: 'none', background: 'transparent', color: 'inherit', cursor: 'pointer', padding: 0, display: 'inline-flex' }}
                    >
                      <RotateCcw size={11} />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="card">
            <h3 className="card-title">
              Built-in Service / Big 4 / Staffing Rules ({filteredBuiltin.length} / {cfg.blocklist.builtin_total})
            </h3>
            <div className="muted" style={{ fontSize: 12, marginBottom: 10 }}>
              Stored locally in Built-in Catalog rules. Click <strong>Allow</strong> on any rule to override it without editing code.
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, maxHeight: 320, overflowY: 'auto' }}>
              {filteredBuiltin.slice(0, builtinBlockLimit).map((name) => (
                <span
                  key={name}
                  className="badge"
                  style={{
                    background: 'var(--surface-alt)',
                    color: 'var(--text)',
                    border: '1px solid var(--border)',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '3px 8px',
                  }}
                >
                  {name}
                  <button
                    type="button"
                    onClick={() => handleUnblockBuiltin(name)}
                    disabled={busy}
                    title={`Allow "${name}" (override built-in rule)`}
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--primary)',
                      cursor: 'pointer',
                      padding: 0,
                      fontSize: 11,
                      fontWeight: 600,
                    }}
                  >
                    Allow
                  </button>
                </span>
              ))}
            </div>
            {filteredBuiltin.length > builtinBlockLimit && (
              <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
                <button type="button" className="btn btn-sm" onClick={() => setBuiltinBlockLimit((n) => n + 60)}>
                  Show 60 more ({filteredBuiltin.length - builtinBlockLimit} remaining)
                </button>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setBuiltinBlockLimit(filteredBuiltin.length)}>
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
                style={{ flex: 1, minWidth: 220 }}
                placeholder='Add custom JD phrase, e.g. "bench hiring" or "payroll transfer"'
                value={newSignal}
                onChange={(e) => setNewSignal(e.target.value)}
              />
              <button type="submit" className="btn btn-sm" disabled={busy || !newSignal.trim()}>
                <Plus size={14} /> Add Signal
              </button>
            </form>
            {cfg.blocklist.custom_service_signals.length > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10 }}>
                {cfg.blocklist.custom_service_signals.map((sig) => (
                  <span
                    key={sig}
                    className="badge"
                    style={{ background: 'var(--primary-soft)', color: 'var(--primary-soft-text)', display: 'inline-flex', alignItems: 'center', gap: 5 }}
                  >
                    {sig}
                    <button
                      type="button"
                      onClick={() => handleRemoveSignal(sig)}
                      style={{ border: 'none', background: 'transparent', color: 'inherit', cursor: 'pointer', padding: 0, display: 'inline-flex' }}
                    >
                      <X size={11} />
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

      {subTab === 'regex' && cfg.regex_rules && (() => {
        const rr = cfg.regex_rules;
        const rxQ = rxSearch.trim().toLowerCase();
        const disabledT = new Set(rr.disabled_builtin_title_regexes);
        const disabledJ = new Set(rr.disabled_builtin_jd_regexes);
        const builtinT = rr.builtin_title_rules.filter((r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ));
        const builtinJ = rr.builtin_jd_rules.filter((r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ));
        return (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            <form className="card" onSubmit={handleTestRegex}>
              <h3 className="card-title">Live Dry-Run Regex Tester</h3>
              <div className="field-grid">
                <div className="field">
                  <label>Sample Job Title</label>
                  <input
                    placeholder="e.g. Java Full Stack Developer - Manager"
                    value={rxTestTitle}
                    onChange={(e) => setRxTestTitle(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Sample JD Snippet (optional)</label>
                  <input
                    placeholder="e.g. Experience with AUTOSAR or Salesforce Apex"
                    value={rxTestJd}
                    onChange={(e) => setRxTestJd(e.target.value)}
                  />
                </div>
              </div>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
                <button type="submit" className="btn btn-sm">Test Against Active Rules</button>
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
                  <label>Scope</label>
                  <select value={rxScope} onChange={(e) => setRxScope(e.target.value as 'title' | 'jd')}>
                    <option value="title">Title Regex</option>
                    <option value="jd">JD Requirements Body Regex</option>
                  </select>
                </div>
                <div className="field">
                  <label>Regex Pattern (case-insensitive) *</label>
                  <input
                    required
                    placeholder={rxScope === 'title' ? 'e.g. \\bblockchain\\b|\\bweb3\\b' : 'e.g. \\bcobol\\b|\\bmainframe\\b'}
                    value={rxPattern}
                    onChange={(e) => setRxPattern(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Human Label</label>
                  <input
                    placeholder="e.g. Web3 / Blockchain role"
                    value={rxLabel}
                    onChange={(e) => setRxLabel(e.target.value)}
                  />
                </div>
              </div>
              <div style={{ marginTop: 10 }}>
                <button type="submit" className="btn btn-primary btn-sm" disabled={busy || !rxPattern.trim()}>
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
                      <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => handleDeleteRegex('title', r.pattern)} style={{ color: 'var(--danger)' }}>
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
                      <button type="button" className="btn btn-ghost btn-sm" disabled={busy} onClick={() => handleDeleteRegex('jd', r.pattern)} style={{ color: 'var(--danger)' }}>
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
                    <div key={`bt-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8, opacity: isOff ? 0.6 : 1 }}>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontWeight: 500, fontSize: 12.5 }}>{r.label} {isOff && <span className="badge" style={{ marginLeft: 6 }}>disabled</span>}</div>
                        <code className="muted" style={{ fontSize: 11, wordBreak: 'break-all' }}>{r.pattern}</code>
                      </div>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() => handleToggleBuiltinRegex('title', r.pattern, isOff)}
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
                    <div key={`bj-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 10px', border: '1px solid var(--border)', borderRadius: 8, opacity: isOff ? 0.6 : 1 }}>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ fontWeight: 500, fontSize: 12.5 }}>{r.label} {isOff && <span className="badge" style={{ marginLeft: 6 }}>disabled</span>}</div>
                        <code className="muted" style={{ fontSize: 11, wordBreak: 'break-all' }}>{r.pattern}</code>
                      </div>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() => handleToggleBuiltinRegex('jd', r.pattern, isOff)}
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
      })()}

      {subTab === 'rules' && runtimeDraft && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <form className="card" onSubmit={handleSaveRuntime}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
              <h3 className="card-title" style={{ margin: 0 }}>Editable Runtime Defaults (SQLite)</h3>
              <button type="button" className="btn btn-sm" onClick={onOpenVault}>
                Edit Profile &amp; Vault
              </button>
            </div>
            <div className="field-grid">
              <div className="field">
                <label>Hard Max Min YOE (reject ≥ N yrs)</label>
                <input
                  type="number"
                  min={2}
                  max={20}
                  value={runtimeDraft.hard_max_min_yoe}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, hard_max_min_yoe: Number(e.target.value) || 7 })}
                />
              </div>
              <div className="field">
                <label>Default Sync Max Age (days)</label>
                <input
                  type="number"
                  min={1}
                  max={180}
                  value={runtimeDraft.default_max_age_days}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_max_age_days: Number(e.target.value) || 21 })}
                />
              </div>
              <div className="field">
                <label>Default AI Verify Batch Limit</label>
                <input
                  type="number"
                  min={1}
                  max={50}
                  value={runtimeDraft.default_ai_verify_limit}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_ai_verify_limit: Number(e.target.value) || 15 })}
                />
              </div>
            </div>
            <div style={{ display: 'flex', gap: 18, marginTop: 14, flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={runtimeDraft.default_free_mode}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_free_mode: e.target.checked })}
                />
                Default to Free Direct Mode on sync
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={runtimeDraft.default_hide_ai_mismatch}
                  onChange={(e) => setRuntimeDraft({ ...runtimeDraft, default_hide_ai_mismatch: e.target.checked })}
                />
                Hide AI Mismatches by default in Job Pipeline
              </label>
            </div>
            <div style={{ marginTop: 14 }}>
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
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
                  <button type="button" className="btn btn-sm" disabled={personalBusy} onClick={() => handleSavePersonal(false)}>
                    Save Personal Config
                  </button>
                  <button type="button" className="btn btn-primary btn-sm" disabled={personalBusy} onClick={() => handleSavePersonal(true)}>
                    {personalBusy ? 'Saving...' : 'Save & Re-score Locally (0 Gemini)'}
                  </button>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Location &amp; Candidate</strong>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={personalBusy} onClick={() => handleResetPersonalSection('location')}>
                      <RotateCcw size={12} /> Reset Section
                    </button>
                  </div>
                  <div className="field-grid">
                    <div className="field">
                      <label>Target Cities (comma-separated)</label>
                      <input value={personalListDrafts.target_cities} onChange={(e) => updateListDraft('target_cities', e.target.value)} />
                    </div>
                    <div className="field">
                      <label>Target City Regex</label>
                      <input value={personalDraft.target_city_regex} onChange={(e) => setPersonalDraft({ ...personalDraft, target_city_regex: e.target.value })} />
                    </div>
                    <div className="field">
                      <label>Candidate YOE</label>
                      <input type="number" step="0.5" min={0} max={30} value={personalDraft.candidate_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, candidate_yoe: parseNumOr(e.target.value, 0) })} />
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 16, marginTop: 8, flexWrap: 'wrap', fontSize: 12.5 }}>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <input type="checkbox" checked={personalDraft.allow_remote_india} onChange={(e) => setPersonalDraft({ ...personalDraft, allow_remote_india: e.target.checked })} />
                      Allow Remote India (flagged for review)
                    </label>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <input type="checkbox" checked={personalDraft.healthcare_badge_enabled} onChange={(e) => setPersonalDraft({ ...personalDraft, healthcare_badge_enabled: e.target.checked })} />
                      Show Healthcare Edge badge (0 score delta)
                    </label>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>YOE &amp; Seniority Gates</strong>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={personalBusy} onClick={() => handleResetPersonalSection('yoe')}>
                      <RotateCcw size={12} /> Reset Section
                    </button>
                  </div>
                  <div className="field-grid">
                    <div className="field"><label>Min YOE</label><input type="number" min={0} max={20} value={personalDraft.min_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, min_yoe: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>Ideal Max YOE</label><input type="number" min={1} max={25} value={personalDraft.ideal_max_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, ideal_max_yoe: Number(e.target.value) || 5 })} /></div>
                    <div className="field"><label>Stretch YOE</label><input type="number" min={1} max={25} value={personalDraft.stretch_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, stretch_yoe: Number(e.target.value) || 6 })} /></div>
                    <div className="field"><label>Hard Reject Min YOE (≥)</label><input type="number" min={2} max={25} value={personalDraft.hard_max_min_yoe} onChange={(e) => setPersonalDraft({ ...personalDraft, hard_max_min_yoe: Number(e.target.value) || 7 })} /></div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Tech Stack &amp; Language Gates</strong>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={personalBusy} onClick={() => handleResetPersonalSection('stack')}>
                      <RotateCcw size={12} /> Reset Section
                    </button>
                  </div>
                  <div className="field-grid">
                    <div className="field"><label>Primary Skills</label><input value={personalListDrafts.primary_skills} onChange={(e) => updateListDraft('primary_skills', e.target.value)} /></div>
                    <div className="field"><label>Allowed Backend Skills</label><input value={personalListDrafts.allowed_backend_skills} onChange={(e) => updateListDraft('allowed_backend_skills', e.target.value)} /></div>
                    <div className="field"><label>Blocked Competing Stacks</label><input value={personalListDrafts.blocked_competing_stacks} onChange={(e) => updateListDraft('blocked_competing_stacks', e.target.value)} /></div>
                    <div className="field"><label>Future Track Skills (protected)</label><input value={personalListDrafts.future_track_skills} onChange={(e) => updateListDraft('future_track_skills', e.target.value)} /></div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Comp, Timing &amp; Scoring Knobs</strong>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={personalBusy} onClick={() => handleResetPersonalSection('scoring')}>
                      <RotateCcw size={12} /> Reset Section
                    </button>
                  </div>
                  <div className="field-grid">
                    <div className="field"><label>Target Min LPA (₹)</label><input type="number" min={1} max={500} value={personalDraft.target_min_lpa} onChange={(e) => setPersonalDraft({ ...personalDraft, target_min_lpa: Number(e.target.value) || 25 })} /></div>
                    <div className="field"><label>Fresh Window (days)</label><input type="number" min={1} max={30} value={personalDraft.fresh_days} onChange={(e) => setPersonalDraft({ ...personalDraft, fresh_days: Number(e.target.value) || 3 })} /></div>
                    <div className="field"><label>Apply Window IST Start (hr)</label><input type="number" min={0} max={23} value={personalDraft.apply_window_ist_start} onChange={(e) => setPersonalDraft({ ...personalDraft, apply_window_ist_start: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>Apply Window IST End (hr)</label><input type="number" min={0} max={23} value={personalDraft.apply_window_ist_end} onChange={(e) => setPersonalDraft({ ...personalDraft, apply_window_ist_end: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>AI Mismatch Chance Cap</label><input type="number" min={0} max={100} value={personalDraft.ai_mismatch_score_cap} onChange={(e) => setPersonalDraft({ ...personalDraft, ai_mismatch_score_cap: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>Feedback Bound (±)</label><input type="number" min={0} max={30} value={personalDraft.feedback_bound} onChange={(e) => setPersonalDraft({ ...personalDraft, feedback_bound: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>Min JD Chars for AI</label><input type="number" min={100} max={2000} value={personalDraft.min_jd_chars_for_ai} onChange={(e) => setPersonalDraft({ ...personalDraft, min_jd_chars_for_ai: Number(e.target.value) || 300 })} /></div>
                  </div>
                </div>

                <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>Sourcing, Additive JSearch &amp; Retention</strong>
                    <button type="button" className="btn btn-ghost btn-sm" disabled={personalBusy} onClick={() => handleResetPersonalSection('sourcing')}>
                      <RotateCcw size={12} /> Reset Section
                    </button>
                  </div>
                  <div className="field-grid">
                    <div className="field"><label>Gmail Alert Label</label><input value={personalDraft.gmail_alert_label} onChange={(e) => setPersonalDraft({ ...personalDraft, gmail_alert_label: e.target.value })} /></div>
                    <div className="field"><label>Gmail Max Messages</label><input type="number" min={10} max={250} value={personalDraft.gmail_max_messages} onChange={(e) => setPersonalDraft({ ...personalDraft, gmail_max_messages: Number(e.target.value) || 100 })} /></div>
                    <div className="field"><label>Direct ATS TTL (days)</label><input type="number" min={7} max={365} value={personalDraft.direct_ats_ttl_days} onChange={(e) => setPersonalDraft({ ...personalDraft, direct_ats_ttl_days: Number(e.target.value) || 60 })} /></div>
                    <div className="field"><label>Missed Sync Expiry Threshold</label><input type="number" min={1} max={10} value={personalDraft.missed_sync_expire_threshold} onChange={(e) => setPersonalDraft({ ...personalDraft, missed_sync_expire_threshold: Number(e.target.value) || 2 })} /></div>
                    <div className="field"><label>Raw Event TTL (days)</label><input type="number" min={1} max={30} value={personalDraft.raw_event_ttl_days} onChange={(e) => setPersonalDraft({ ...personalDraft, raw_event_ttl_days: Number(e.target.value) || 3 })} /></div>
                    <div className="field"><label>JSearch Reserve Buffer</label><input type="number" min={0} max={500} value={personalDraft.jsearch_reserve_buffer} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_reserve_buffer: parseNumOr(e.target.value, 0) })} /></div>
                    <div className="field"><label>JSearch Max Credits / Sync</label><input type="number" min={1} max={100} value={personalDraft.jsearch_max_credits_per_sync} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_max_credits_per_sync: Number(e.target.value) || 15 })} /></div>
                    <div className="field">
                      <label>JSearch Date Posted</label>
                      <select value={personalDraft.jsearch_date_posted} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_date_posted: e.target.value as PersonalConfig['jsearch_date_posted'] })}>
                        <option value="today">today</option>
                        <option value="3days">3days</option>
                        <option value="week">week</option>
                        <option value="month">month</option>
                        <option value="all">all</option>
                      </select>
                    </div>
                  </div>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 8, fontSize: 12.5 }}>
                    <input type="checkbox" checked={personalDraft.jsearch_enabled} onChange={(e) => setPersonalDraft({ ...personalDraft, jsearch_enabled: e.target.checked })} />
                    Enable additive JSearch auto-paced discovery (SerpApi stays untouched)
                  </label>
                  <div className="field-grid" style={{ marginTop: 8 }}>
                    <div className="field">
                      <label>JSearch Rotated Queries (one per line)</label>
                      <textarea rows={3} value={personalListDrafts.jsearch_queries} onChange={(e) => updateListDraft('jsearch_queries', e.target.value)} />
                    </div>
                    <div className="field">
                      <label>JSearch Target Company Queries (one per line)</label>
                      <textarea rows={3} value={personalListDrafts.jsearch_target_company_queries} onChange={(e) => updateListDraft('jsearch_target_company_queries', e.target.value)} />
                    </div>
                  </div>
                  <div className="field" style={{ marginTop: 8 }}>
                    <label>Bad Apply Domains (comma-separated)</label>
                    <input value={personalListDrafts.bad_apply_domains} onChange={(e) => updateListDraft('bad_apply_domains', e.target.value)} />
                  </div>
                  <div className="field-grid" style={{ marginTop: 8 }}>
                    <div className="field">
                      <label>Engineering Title Keywords (comma-separated)</label>
                      <input value={personalListDrafts.eng_title_keywords} onChange={(e) => updateListDraft('eng_title_keywords', e.target.value)} />
                    </div>
                    <div className="field">
                      <label>Gmail Sender Rules (comma-separated)</label>
                      <input value={personalListDrafts.gmail_sender_rules} onChange={(e) => updateListDraft('gmail_sender_rules', e.target.value)} />
                    </div>
                    <div className="field">
                      <label>JSearch Excluded Publishers (comma-separated)</label>
                      <input value={personalListDrafts.jsearch_exclude_publishers} onChange={(e) => updateListDraft('jsearch_exclude_publishers', e.target.value)} />
                    </div>
                  </div>
                </div>
              </div>
            </div>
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
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <div>
                  <h3 className="card-title" style={{ marginBottom: 4, justifyContent: 'flex-start', flexWrap: 'wrap', gap: 6 }}>
                    <Mail size={15} />
                    <span>Gmail Alert Ingestion (Desktop OAuth · <code>gmail.readonly</code>)</span>
                  </h3>
                  <div className="muted" style={{ fontSize: 12.5 }}>
                    Zero scraping. Reads <strong>only</strong> your <code>{gmail.label}</code> label and auto-refreshes OAuth silently on startup and sync.
                  </div>
                </div>
                <span
                  className="badge"
                  style={{
                    background: gmail.connected ? 'var(--success-soft)' : 'var(--warning-soft)',
                    color: gmail.connected ? 'var(--success)' : 'var(--warning)',
                  }}
                >
                  {gmail.connected ? 'Configured' : 'Not Configured'}
                </span>
              </div>

              <form onSubmit={handleSaveGmailSettings} style={{ display: 'flex', gap: 10, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                <div className="field" style={{ width: 200 }}>
                  <label>Gmail Label Filter</label>
                  <input value={gmailLabelDraft} onChange={(e) => setGmailLabelDraft(e.target.value)} placeholder="JobAlerts" />
                </div>
                <div className="field" style={{ width: 140 }}>
                  <label>Lookback (days)</label>
                  <input type="number" min={1} max={60} value={gmailDaysDraft} onChange={(e) => setGmailDaysDraft(Number(e.target.value) || 7)} />
                </div>
                <button type="submit" className="btn btn-sm" disabled={gmailBusy}>Save Filter</button>
                <button
                  type="button"
                  className="btn btn-sm"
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
                    <button type="button" className="btn btn-primary btn-sm" disabled={sync.running} onClick={() => sync.startGmailSync()}>
                      Sync JobAlerts Now
                    </button>
                  </>
                )}
              </form>

              <div className="muted" style={{ marginTop: 8, fontSize: 12 }}>
                {gmail.connected && gmail.email ? <>Account: <strong>{gmail.email}</strong> · </> : null}
                Processed messages: <strong>{gmail.processed_count}</strong>
                {gmail.last_sync_at ? ` · Last synced: ${new Date(gmail.last_sync_at).toLocaleString()}` : ''}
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
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <div>
                  <h3 className="card-title" style={{ marginBottom: 4 }}>{isSerp ? 'SerpApi (shared across Google Jobs & Workday X-Ray)' : agg.label}</h3>
                  <div className="muted" style={{ fontSize: 12.5 }}>{agg.free_quota_note}</div>
                </div>
                <span
                  className="badge"
                  style={{
                    background: agg.configured ? 'var(--success-soft)' : 'var(--warning-soft)',
                    color: agg.configured ? 'var(--success)' : 'var(--warning)',
                  }}
                >
                  {agg.configured ? 'Key Configured' : 'Not Configured'}
                </span>
              </div>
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
                    disabled={probingJs}
                    onClick={handleProbeJsearch}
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
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
              <div>
                <h3 className="card-title" style={{ marginBottom: 4 }}>Gemini JD Verifier</h3>
                <div className="muted" style={{ fontSize: 12.5 }}>{cfg.quotas.gemini.note}</div>
              </div>
              <span
                className="badge"
                style={{
                  background: cfg.quotas.gemini.configured ? 'var(--success-soft)' : 'var(--warning-soft)',
                  color: cfg.quotas.gemini.configured ? 'var(--success)' : 'var(--warning)',
                }}
              >
                {cfg.quotas.gemini.configured ? cfg.quotas.gemini.model : 'Not Configured'}
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
