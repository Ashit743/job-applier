import React, { useId } from 'react';
import type { PersonalConfig, RuntimeConfig } from '../../types';

interface RuntimeDefaultsCardProps {
  runtimeDraft: RuntimeConfig;
  setRuntimeDraft: (next: RuntimeConfig) => void;
  personalDraft: PersonalConfig | null;
  busy: boolean;
  onSave: (e: React.FormEvent) => void;
  onOpenVault: () => void;
}

export function RuntimeDefaultsCard({
  runtimeDraft,
  setRuntimeDraft,
  personalDraft,
  busy,
  onSave,
  onOpenVault,
}: RuntimeDefaultsCardProps) {
  const idPrefix = useId();

  return (
    <form className="card" onSubmit={onSave}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
        <h3 className="card-title" style={{ margin: 0 }}>Runtime Defaults (SQLite)</h3>
        <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={onOpenVault}>
          Edit in Profile &amp; Resumes →
        </button>
      </div>
      <div className="field-grid">
        <div className="field">
          <label htmlFor={`${idPrefix}-rt-max-yoe`}>Hard Max Min YOE (reject ≥ N yrs)</label>
          {personalDraft ? (
            <div
              id={`${idPrefix}-rt-max-yoe`}
              className="rd-inset"
              style={{
                height: 'var(--control-h)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '0 12px',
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
          Hide mismatches by default in Pipeline
        </label>
      </div>
      <div style={{ marginTop: 14 }}>
        <button type="submit" className="btn btn-primary btn-sm" style={{ minHeight: 30 }} disabled={busy}>
          {busy ? 'Saving…' : 'Save Configuration'}
        </button>
      </div>
    </form>
  );
}
