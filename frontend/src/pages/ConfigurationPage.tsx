import { useCallback, useEffect, useId, useState } from 'react';
import { Ban, ChevronDown, ChevronRight, Filter, RefreshCw, ShieldCheck, SlidersHorizontal } from 'lucide-react';
import { api } from '../api';
import { useSync } from '../context/SyncContext';
import type { AppConfigResponse, GmailOAuthStatus, PersonalConfig, RuntimeConfig } from '../types';
import { BlocklistSection } from '../components/config/BlocklistSection';
import {
  PersonalConfigEditor,
  type PersonalListKey,
  buildListDrafts,
} from '../components/config/PersonalConfigEditor';
import { QuotasGmailSection } from '../components/config/QuotasGmailSection';
import { RegexRulesSection } from '../components/config/RegexRulesSection';
import { RuntimeDefaultsCard } from '../components/config/RuntimeDefaultsCard';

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

const SOURCE_BADGE: Record<string, { label: string; bg: string; fg: string }> = {
  profile_db: { label: 'Profile DB', bg: 'var(--success-soft)', fg: 'var(--success)' },
  config_db: { label: 'Config DB', bg: 'var(--primary-soft)', fg: 'var(--primary-soft-text)' },
  hybrid: { label: 'Hybrid', bg: 'var(--warning-soft)', fg: 'var(--warning)' },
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
  const [personalBusy, setPersonalBusy] = useState(false);
  const [runtimeDraft, setRuntimeDraft] = useState<RuntimeConfig | null>(null);
  const [personalDraft, setPersonalDraft] = useState<PersonalConfig | null>(null);
  const [personalListDrafts, setPersonalListDrafts] = useState<Record<PersonalListKey, string> | null>(null);
  const [personalError, setPersonalError] = useState<string | null>(null);
  const [gmail, setGmail] = useState<GmailOAuthStatus | null>(null);
  const [gmailError, setGmailError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [regexDisclosureOpen, setRegexDisclosureOpen] = useState(subTab === 'regex');

  useEffect(() => {
    if (subTab === 'regex') setRegexDisclosureOpen(true);
  }, [subTab]);

  const loadConfig = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    setGmailError(null);
    setPersonalError(null);
    const [cfgRes, gmRes, pcfgRes] = await Promise.allSettled([
      api.getConfig(),
      api.getGmailStatus(),
      api.getPersonalConfig(),
    ]);

    if (cfgRes.status === 'fulfilled') {
      setCfg(cfgRes.value);
      setRuntimeDraft(cfgRes.value.runtime);
    } else {
      setLoadError(cfgRes.reason instanceof Error ? cfgRes.reason.message : 'Failed to load configuration.');
    }

    if (gmRes.status === 'fulfilled') {
      setGmail(gmRes.value);
    } else {
      setGmailError(gmRes.reason instanceof Error ? `Gmail status unavailable: ${gmRes.reason.message}` : 'Gmail status unavailable.');
    }

    if (pcfgRes.status === 'fulfilled' && pcfgRes.value?.config) {
      setPersonalDraft(pcfgRes.value.config);
      setPersonalListDrafts(buildListDrafts(pcfgRes.value.config));
    } else if (pcfgRes.status === 'rejected') {
      setPersonalError(
        pcfgRes.reason instanceof Error
          ? `Personal config unavailable: ${pcfgRes.reason.message}`
          : 'Personal config unavailable.',
      );
    }

    setLoading(false);
  }, []);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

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
          ? `Personal config saved & re-scored ${res.reclassification?.rescored ?? 0} job(s).`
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

  if (loading && !cfg) {
    return <div className="card muted">Loading configuration…</div>;
  }
  if (!cfg) {
    return (
      <div className="card" role="alert" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <span className="muted">{loadError || 'Could not load configuration.'}</span>
        <button type="button" className="btn btn-sm" onClick={() => void loadConfig()}>
          <RefreshCw size={13} aria-hidden="true" /> Retry
        </button>
      </div>
    );
  }

  const totalRegexCount =
    (cfg.regex_rules?.custom_title_rules.length ?? 0) +
    (cfg.regex_rules?.custom_jd_rules.length ?? 0) +
    (cfg.regex_rules?.builtin_title_rules.length ?? 0) +
    (cfg.regex_rules?.builtin_jd_rules.length ?? 0);

  const showRulesView = subTab === 'rules' || (foldRegexIntoRules && subTab === 'regex');
  const showStandaloneRegex = !foldRegexIntoRules && subTab === 'regex';

  return (
    <div>
      {!hideSubTabs && (
        <>
          <div className="tabs">
            <button type="button" className={`tab-btn ${subTab === 'blocklist' ? 'active' : ''}`} onClick={() => setSubTab('blocklist')}>
              <Ban size={14} style={{ marginRight: 6, verticalAlign: -2 }} aria-hidden="true" />
              Blocked Companies ({cfg.blocklist.user_blocked.length + cfg.blocklist.builtin_blocked.length})
            </button>
            <button type="button" className={`tab-btn ${subTab === 'quotas' ? 'active' : ''}`} onClick={() => setSubTab('quotas')}>
              <ShieldCheck size={14} style={{ marginRight: 6, verticalAlign: -2 }} aria-hidden="true" />
              Quotas &amp; Gmail
            </button>
            <button type="button" className={`tab-btn ${subTab === 'rules' ? 'active' : ''}`} onClick={() => setSubTab('rules')}>
              <SlidersHorizontal size={14} style={{ marginRight: 6, verticalAlign: -2 }} aria-hidden="true" />
              Rules &amp; Profile Sources
            </button>
            <button type="button" className={`tab-btn ${subTab === 'regex' ? 'active' : ''}`} onClick={() => setSubTab('regex')}>
              <Filter size={14} style={{ marginRight: 6, verticalAlign: -2 }} aria-hidden="true" />
              Regex Rules ({totalRegexCount})
            </button>
          </div>
          <div className="muted" style={{ fontSize: 12, marginBottom: 14 }}>
            Watchlisted target companies are managed under{' '}
            <button type="button" className="btn-link" onClick={onOpenCompanies}>
              Watchlist &amp; ATS
            </button>
            .
          </div>
        </>
      )}

      {subTab === 'blocklist' && (
        <BlocklistSection
          cfg={cfg}
          busy={busy}
          setBusy={setBusy}
          onConfigUpdated={setCfg}
          onRefresh={onRefresh}
          notify={notify}
        />
      )}

      {showStandaloneRegex && cfg.regex_rules && (
        <div className="card">
          <RegexRulesSection
            regexRules={cfg.regex_rules}
            busy={busy}
            setBusy={setBusy}
            onConfigUpdated={setCfg}
            onRefresh={onRefresh}
            notify={notify}
          />
        </div>
      )}

      {showRulesView && runtimeDraft && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {personalError && (
            <div
              className="alert alert-warn"
              role="alert"
              style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}
            >
              <span>{personalError}</span>
              <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={() => void loadConfig()}>
                <RefreshCw size={13} aria-hidden="true" /> Retry
              </button>
            </div>
          )}

          <RuntimeDefaultsCard
            runtimeDraft={runtimeDraft}
            setRuntimeDraft={setRuntimeDraft}
            personalDraft={personalDraft}
            busy={busy}
            onSave={(e) => void handleSaveRuntime(e)}
            onOpenVault={onOpenVault}
          />

          {personalDraft && personalListDrafts && (
            <PersonalConfigEditor
              personalDraft={personalDraft}
              setPersonalDraft={setPersonalDraft}
              setRuntimeDraft={setRuntimeDraft}
              listDrafts={personalListDrafts}
              onUpdateListDraft={(key, value) =>
                setPersonalListDrafts((prev) => (prev ? { ...prev, [key]: value } : prev))
              }
              busy={personalBusy}
              onSave={(rescore) => void handleSavePersonal(rescore)}
              onResetSection={(section) => handleResetPersonalSection(section)}
            />
          )}

          {foldRegexIntoRules && cfg.regex_rules && (
            <section
              aria-label="Advanced Regex Rules"
              style={{
                border: '1px solid var(--rd-hairline)',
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
                  {regexDisclosureOpen ? <ChevronDown size={15} aria-hidden="true" /> : <ChevronRight size={15} aria-hidden="true" />}
                  <Filter size={14} aria-hidden="true" />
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
                  style={{ borderTop: '1px solid var(--rd-hairline)', padding: 16 }}
                >
                  <RegexRulesSection
                    regexRules={cfg.regex_rules}
                    busy={busy}
                    setBusy={setBusy}
                    onConfigUpdated={setCfg}
                    onRefresh={onRefresh}
                    notify={notify}
                  />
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
                    <th scope="col">Setting / Rule</th>
                    <th scope="col">Source</th>
                    <th scope="col">Current Behavior</th>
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
                        <td className="muted" style={{ fontSize: 12.5 }}>
                          {row.detail
                            .replace(/Regex Rules tab/gi, 'Regex Rules (Adv) section below')
                            .replace(/Not set\s*·\s*Notice:/gi, 'Notice: Not set')
                            .replace(/\b1 roles\b/gi, '1 role')}
                        </td>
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
        <QuotasGmailSection
          cfg={cfg}
          gmail={gmail}
          gmailError={gmailError}
          onGmailUpdated={setGmail}
          onReloadConfig={loadConfig}
          onRefresh={onRefresh}
          notify={notify}
        />
      )}
    </div>
  );
}
