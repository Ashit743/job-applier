import { useEffect, useId, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '../../api';

export interface ThinJdCalloutProps {
  jobId: number;
  jdLen: number;
  isClosed?: boolean;
  onUpdated: () => void | Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
  className?: string;
}

export function ThinJdCallout({
  jobId,
  jdLen,
  isClosed = false,
  onUpdated,
  notify,
  className,
}: ThinJdCalloutProps) {
  const textareaId = useId();
  const [enriching, setEnriching] = useState(false);
  const [showPaste, setShowPaste] = useState(false);
  const [pastedJd, setPastedJd] = useState('');
  const [saving, setSaving] = useState(false);
  const latestJobIdRef = useRef(jobId);
  latestJobIdRef.current = jobId;

  useEffect(() => {
    setShowPaste(false);
    setPastedJd('');
    setEnriching(false);
    setSaving(false);
  }, [jobId]);

  if (jdLen >= 300) return null;

  const handleFetchFullJd = async () => {
    if (enriching || isClosed) return;
    const targetId = jobId;
    setEnriching(true);
    try {
      const res = await api.enrichJob(targetId);
      if (latestJobIdRef.current !== targetId) return;
      if (res.enriched) {
        notify(`Fetched full JD (${res.jd_len} chars)${res.source ? ` via ${res.source}` : ''}.`);
        await onUpdated();
      } else {
        notify(res.reason || 'Could not fetch full JD — paste it manually below.', true);
        setShowPaste(true);
      }
    } catch (err) {
      if (latestJobIdRef.current !== targetId) return;
      notify(err instanceof Error ? err.message : 'Failed to fetch full JD', true);
    } finally {
      if (latestJobIdRef.current === targetId) setEnriching(false);
    }
  };

  const handleSavePastedJd = async () => {
    const trimmed = pastedJd.trim();
    if (!trimmed || saving) return;
    const targetId = jobId;
    setSaving(true);
    try {
      await api.updateJob(targetId, { jd_raw: trimmed });
      if (latestJobIdRef.current !== targetId) return;
      setShowPaste(false);
      setPastedJd('');
      notify('JD saved & rescored locally (0 Gemini quota).');
      await onUpdated();
    } catch (err) {
      if (latestJobIdRef.current !== targetId) return;
      notify(err instanceof Error ? err.message : 'Failed to save JD', true);
    } finally {
      if (latestJobIdRef.current === targetId) setSaving(false);
    }
  };

  const trimmedLen = pastedJd.trim().length;

  return (
    <div
      className={className ? `rd-inline-jd-box ${className}` : 'rd-inline-jd-box'}
      role="region"
      aria-label="Insufficient job description"
      style={{
        background: 'var(--warning-soft)',
        border: '1px solid var(--border)',
        borderRadius: 10,
        padding: '11px 13px',
        color: 'var(--text)',
        maxHeight: 'none',
        whiteSpace: 'normal',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ fontSize: 12.5, lineHeight: 1.45, flex: '1 1 220px' }}>
          <strong style={{ color: 'var(--warning)' }}>Insufficient JD text ({jdLen} chars)</strong>
          {' — '}fetch or paste full JD before stack evaluation. Gemini verification skips stubs under 300 chars.
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            style={{ minHeight: 28 }}
            disabled={enriching || isClosed}
            title={isClosed ? 'Job is closed/inactive' : 'Fetch official full JD'}
            onClick={handleFetchFullJd}
          >
            <RefreshCw size={12} /> {enriching ? 'Fetching…' : 'Fetch Full JD'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            style={{ minHeight: 28 }}
            aria-expanded={showPaste}
            onClick={() => setShowPaste((v) => !v)}
          >
            {showPaste ? 'Hide Paste Box' : 'Paste JD'}
          </button>
        </div>
      </div>

      {showPaste && (
        <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
          <label
            htmlFor={textareaId}
            style={{ fontSize: 11.5, fontWeight: 500, color: 'var(--text-muted)' }}
          >
            Full job description (300+ chars unlocks stack evaluation &amp; Gemini verification)
          </label>
          <textarea
            id={textareaId}
            rows={5}
            value={pastedJd}
            onChange={(e) => setPastedJd(e.target.value)}
            placeholder="Paste the full job description here…"
            style={{ width: '100%', fontSize: 12.5 }}
          />
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
              flexWrap: 'wrap',
            }}
          >
            <span className="muted tabular" style={{ fontSize: 11.5 }}>
              {trimmedLen} chars{trimmedLen > 0 && trimmedLen < 300 ? ' (need ≥300 for full evaluation)' : ''}
            </span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ minHeight: 28 }}
                onClick={() => {
                  setShowPaste(false);
                  setPastedJd('');
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ minHeight: 28 }}
                disabled={saving || trimmedLen === 0}
                onClick={handleSavePastedJd}
              >
                {saving ? 'Saving…' : 'Save & Rescore'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
