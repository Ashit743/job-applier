import { useId } from 'react';
import { RotateCcw } from 'lucide-react';
import type { PersonalConfig, RuntimeConfig } from '../../types';
import { InlineConfirm } from '../InlineConfirm';

export type PersonalListKey =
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

export const buildListDrafts = (c: PersonalConfig): Record<PersonalListKey, string> => ({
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

interface PersonalConfigEditorProps {
  personalDraft: PersonalConfig;
  setPersonalDraft: (next: PersonalConfig) => void;
  setRuntimeDraft: React.Dispatch<React.SetStateAction<RuntimeConfig | null>>;
  listDrafts: Record<PersonalListKey, string>;
  onUpdateListDraft: (key: PersonalListKey, value: string) => void;
  busy: boolean;
  onSave: (rescore: boolean) => void;
  onResetSection: (section: string) => void | Promise<void>;
}

export function PersonalConfigEditor({
  personalDraft,
  setPersonalDraft,
  setRuntimeDraft,
  listDrafts,
  onUpdateListDraft,
  busy,
  onSave,
  onResetSection,
}: PersonalConfigEditorProps) {
  const idPrefix = useId();

  return (
    <div className="card" style={{ paddingBottom: 0 }}>
      <div style={{ marginBottom: 14 }}>
        <h3 className="card-title" style={{ margin: 0 }}>
          Personal Targeting &amp; Sourcing Config (v{personalDraft.schema_version})
        </h3>
        <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
          Saved locally under Personal Settings. Security invariants &amp; API secrets remain in your local environment file.
        </div>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingBottom: 14 }}>
        <section className="rd-inset" aria-label="Location and candidate settings">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Location &amp; Candidate</strong>
            <InlineConfirm
              label={<><RotateCcw size={12} aria-hidden="true" /> Reset Section</>}
              confirmLabel="Reset"
              cancelLabel="Cancel"
              variant="ghost"
              size="sm"
              disabled={busy}
              ariaLabel="Reset Location & Candidate section to defaults"
              onConfirm={() => onResetSection('location')}
            />
          </div>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-cities`}>Target Cities (comma-separated)</label>
              <input id={`${idPrefix}-pc-cities`} value={listDrafts.target_cities} onChange={(e) => onUpdateListDraft('target_cities', e.target.value)} />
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
        </section>

        <section className="rd-inset" aria-label="YOE and seniority gates">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>YOE &amp; Seniority Gates</strong>
            <InlineConfirm
              label={<><RotateCcw size={12} aria-hidden="true" /> Reset Section</>}
              confirmLabel="Reset"
              cancelLabel="Cancel"
              variant="ghost"
              size="sm"
              disabled={busy}
              ariaLabel="Reset YOE & Seniority Gates section to defaults"
              onConfirm={() => onResetSection('yoe')}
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
        </section>

        <section className="rd-inset" aria-label="Tech stack and language gates">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Tech Stack &amp; Language Gates</strong>
            <InlineConfirm
              label={<><RotateCcw size={12} aria-hidden="true" /> Reset Section</>}
              confirmLabel="Reset"
              cancelLabel="Cancel"
              variant="ghost"
              size="sm"
              disabled={busy}
              ariaLabel="Reset Tech Stack & Language Gates section to defaults"
              onConfirm={() => onResetSection('stack')}
            />
          </div>
          <div className="field-grid">
            <div className="field"><label htmlFor={`${idPrefix}-pc-primary`}>Primary Skills</label><input id={`${idPrefix}-pc-primary`} value={listDrafts.primary_skills} onChange={(e) => onUpdateListDraft('primary_skills', e.target.value)} /></div>
            <div className="field"><label htmlFor={`${idPrefix}-pc-backend`}>Allowed Backend Skills</label><input id={`${idPrefix}-pc-backend`} value={listDrafts.allowed_backend_skills} onChange={(e) => onUpdateListDraft('allowed_backend_skills', e.target.value)} /></div>
            <div className="field"><label htmlFor={`${idPrefix}-pc-blocked-stack`}>Blocked Competing Stacks</label><input id={`${idPrefix}-pc-blocked-stack`} value={listDrafts.blocked_competing_stacks} onChange={(e) => onUpdateListDraft('blocked_competing_stacks', e.target.value)} /></div>
            <div className="field"><label htmlFor={`${idPrefix}-pc-future`}>Future Track Skills (protected)</label><input id={`${idPrefix}-pc-future`} value={listDrafts.future_track_skills} onChange={(e) => onUpdateListDraft('future_track_skills', e.target.value)} /></div>
          </div>
        </section>

        <section className="rd-inset" aria-label="Compensation, timing, and scoring knobs">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Comp, Timing &amp; Scoring Knobs</strong>
            <InlineConfirm
              label={<><RotateCcw size={12} aria-hidden="true" /> Reset Section</>}
              confirmLabel="Reset"
              cancelLabel="Cancel"
              variant="ghost"
              size="sm"
              disabled={busy}
              ariaLabel="Reset Comp, Timing & Scoring Knobs section to defaults"
              onConfirm={() => onResetSection('scoring')}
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
        </section>

        <section className="rd-inset" aria-label="Sourcing, JSearch, and retention settings">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>Sourcing, Additive JSearch &amp; Retention</strong>
            <InlineConfirm
              label={<><RotateCcw size={12} aria-hidden="true" /> Reset Section</>}
              confirmLabel="Reset"
              cancelLabel="Cancel"
              variant="ghost"
              size="sm"
              disabled={busy}
              ariaLabel="Reset Sourcing, Additive JSearch & Retention section to defaults"
              onConfirm={() => onResetSection('sourcing')}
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
            Enable additive JSearch auto-paced discovery
          </label>
          <div className="field-grid" style={{ marginTop: 8 }}>
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-js-q`}>JSearch Rotated Queries (one per line)</label>
              <textarea id={`${idPrefix}-pc-js-q`} rows={3} value={listDrafts.jsearch_queries} onChange={(e) => onUpdateListDraft('jsearch_queries', e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-js-tq`}>JSearch Target Company Queries (one per line)</label>
              <textarea id={`${idPrefix}-pc-js-tq`} rows={3} value={listDrafts.jsearch_target_company_queries} onChange={(e) => onUpdateListDraft('jsearch_target_company_queries', e.target.value)} />
            </div>
          </div>
          <div className="field" style={{ marginTop: 8 }}>
            <label htmlFor={`${idPrefix}-pc-bad-dom`}>Bad Apply Domains (comma-separated)</label>
            <input id={`${idPrefix}-pc-bad-dom`} value={listDrafts.bad_apply_domains} onChange={(e) => onUpdateListDraft('bad_apply_domains', e.target.value)} />
          </div>
          <div className="field-grid" style={{ marginTop: 8 }}>
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-eng-kw`}>Engineering Title Keywords (comma-separated)</label>
              <input id={`${idPrefix}-pc-eng-kw`} value={listDrafts.eng_title_keywords} onChange={(e) => onUpdateListDraft('eng_title_keywords', e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-gm-senders`}>Gmail Sender Rules (comma-separated)</label>
              <input id={`${idPrefix}-pc-gm-senders`} value={listDrafts.gmail_sender_rules} onChange={(e) => onUpdateListDraft('gmail_sender_rules', e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-pc-js-excl`}>JSearch Excluded Publishers (comma-separated)</label>
              <input id={`${idPrefix}-pc-js-excl`} value={listDrafts.jsearch_exclude_publishers} onChange={(e) => onUpdateListDraft('jsearch_exclude_publishers', e.target.value)} />
            </div>
          </div>
        </section>
      </div>

      {/* Sticky save bar */}
      <div className="rd-sticky-save" style={{ margin: '0 -22px' }}>
        <span className="muted" style={{ fontSize: 12 }}>
          Local re-score updates match scores using 0 Gemini calls.
        </span>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} disabled={busy} onClick={() => onSave(false)}>
            Save Personal Config
          </button>
          <button type="button" className="btn btn-primary btn-sm" style={{ minHeight: 28 }} disabled={busy} onClick={() => onSave(true)}>
            {busy ? 'Saving…' : 'Save & Re-score Locally'}
          </button>
        </div>
      </div>
    </div>
  );
}
