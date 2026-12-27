import React, { useId, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { api } from '../../api';
import type { AppConfigResponse, RegexRulesConfig } from '../../types';

interface RegexRulesSectionProps {
  regexRules: RegexRulesConfig;
  busy: boolean;
  setBusy: (b: boolean) => void;
  onConfigUpdated: (next: AppConfigResponse) => void;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function RegexRulesSection({
  regexRules,
  busy,
  setBusy,
  onConfigUpdated,
  onRefresh,
  notify,
}: RegexRulesSectionProps) {
  const idPrefix = useId();
  const [rxScope, setRxScope] = useState<'title' | 'jd'>('title');
  const [rxPattern, setRxPattern] = useState('');
  const [rxLabel, setRxLabel] = useState('');
  const [rxSearch, setRxSearch] = useState('');
  const [rxTestTitle, setRxTestTitle] = useState('');
  const [rxTestJd, setRxTestJd] = useState('');
  const [rxTestResult, setRxTestResult] = useState<{
    title_matched: boolean;
    title_reason: string;
    jd_matched: boolean;
    jd_reason: string;
  } | null>(null);

  const rxQ = rxSearch.trim().toLowerCase();
  const disabledT = new Set(regexRules.disabled_builtin_title_regexes);
  const disabledJ = new Set(regexRules.disabled_builtin_jd_regexes);
  const builtinT = regexRules.builtin_title_rules.filter(
    (r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ),
  );
  const builtinJ = regexRules.builtin_jd_rules.filter(
    (r) => !rxQ || r.label.toLowerCase().includes(rxQ) || r.pattern.toLowerCase().includes(rxQ),
  );
  const disabledBadgeStyle: React.CSSProperties = {
    marginLeft: 6,
    background: 'var(--surface)',
    color: 'var(--text-muted)',
    border: '1px solid var(--rd-hairline-strong)',
    fontSize: 'var(--text-xs)',
    fontWeight: 600,
  };

  const handleAddRegex = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rxPattern.trim()) return;
    setBusy(true);
    try {
      const res = await api.addRegexRule(rxScope, rxPattern.trim(), rxLabel.trim());
      onConfigUpdated(res);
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
      onConfigUpdated(res);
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
      onConfigUpdated(res);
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

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <form className="rd-inset" onSubmit={handleTestRegex}>
        <h4 style={{ margin: '0 0 10px', fontSize: 13.5, fontWeight: 600 }}>Live Dry-Run Regex Tester</h4>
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
              Title:{' '}
              <strong style={{ color: rxTestResult.title_matched ? 'var(--danger)' : 'var(--success)' }}>
                {rxTestResult.title_matched ? `REJECT (${rxTestResult.title_reason})` : 'PASS'}
              </strong>
              {' · '}
              Title+JD:{' '}
              <strong style={{ color: rxTestResult.jd_matched ? 'var(--danger)' : 'var(--success)' }}>
                {rxTestResult.jd_matched ? `REJECT (${rxTestResult.jd_reason})` : 'PASS'}
              </strong>
            </span>
          )}
        </div>
      </form>

      <form className="rd-inset" onSubmit={handleAddRegex}>
        <h4 style={{ margin: '0 0 10px', fontSize: 13.5, fontWeight: 600 }}>
          Add Custom Regex Disqualifier
        </h4>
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
            <Plus size={14} aria-hidden="true" /> Add Regex &amp; Re-score
          </button>
        </div>
      </form>

      {(regexRules.custom_title_rules.length > 0 || regexRules.custom_jd_rules.length > 0) && (
        <div className="rd-inset">
          <h4 style={{ margin: '0 0 8px', fontSize: 13.5, fontWeight: 600 }}>
            Your Custom Regex Rules ({regexRules.custom_title_rules.length + regexRules.custom_jd_rules.length})
          </h4>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {regexRules.custom_title_rules.map((r) => (
              <div key={`ct-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 0', borderBottom: '1px solid var(--rd-hairline)' }}>
                <div style={{ minWidth: 0 }}>
                  <span className="badge" style={{ marginRight: 6, background: 'var(--primary-soft)', color: 'var(--primary-soft-text)' }}>title</span>
                  <strong>{r.label}</strong> <code className="muted" style={{ marginLeft: 6, fontSize: 11.5 }}>{r.pattern}</code>
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={busy}
                  aria-label={`Delete custom title regex ${r.label}`}
                  onClick={() => void handleDeleteRegex('title', r.pattern)}
                  style={{ color: 'var(--danger)', minWidth: 28, minHeight: 28, padding: '0 6px' }}
                >
                  <Trash2 size={13} aria-hidden="true" />
                </button>
              </div>
            ))}
            {regexRules.custom_jd_rules.map((r) => (
              <div key={`cj-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 0', borderBottom: '1px solid var(--rd-hairline)' }}>
                <div style={{ minWidth: 0 }}>
                  <span className="badge" style={{ marginRight: 6, background: 'var(--warning-soft)', color: 'var(--warning)' }}>jd</span>
                  <strong>{r.label}</strong> <code className="muted" style={{ marginLeft: 6, fontSize: 11.5 }}>{r.pattern}</code>
                </div>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={busy}
                  aria-label={`Delete custom JD regex ${r.label}`}
                  onClick={() => void handleDeleteRegex('jd', r.pattern)}
                  style={{ color: 'var(--danger)', minWidth: 28, minHeight: 28, padding: '0 6px' }}
                >
                  <Trash2 size={13} aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="rd-inset">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
          <h4 style={{ margin: 0, fontSize: 13.5, fontWeight: 600 }}>Built-in Title &amp; JD Rules</h4>
          <input
            type="search"
            aria-label="Filter built-in regex rules"
            style={{ width: 230 }}
            placeholder="Filter rules or patterns…"
            value={rxSearch}
            onChange={(e) => setRxSearch(e.target.value)}
          />
        </div>
        <div style={{ fontWeight: 600, fontSize: 12.5, marginBottom: 6 }}>Title Disqualifiers ({builtinT.length})</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginBottom: 14, maxHeight: 280, overflowY: 'auto' }}>
          {builtinT.map((r) => {
            const isOff = disabledT.has(r.pattern);
            return (
              <div key={`bt-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 0', borderBottom: '1px solid var(--rd-hairline)', opacity: isOff ? 0.72 : 1 }}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontWeight: 500, fontSize: 12.5 }}>
                    {r.label}
                    {isOff && <span className="badge" style={disabledBadgeStyle}>Disabled</span>}
                  </div>
                  <code className="muted" style={{ fontSize: 'var(--text-xs)', wordBreak: 'break-all' }}>{r.pattern}</code>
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
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 240, overflowY: 'auto' }}>
          {builtinJ.map((r) => {
            const isOff = disabledJ.has(r.pattern);
            return (
              <div key={`bj-${r.pattern}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '6px 0', borderBottom: '1px solid var(--rd-hairline)', opacity: isOff ? 0.72 : 1 }}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontWeight: 500, fontSize: 12.5 }}>
                    {r.label}
                    {isOff && <span className="badge" style={disabledBadgeStyle}>Disabled</span>}
                  </div>
                  <code className="muted" style={{ fontSize: 'var(--text-xs)', wordBreak: 'break-all' }}>{r.pattern}</code>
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
}
