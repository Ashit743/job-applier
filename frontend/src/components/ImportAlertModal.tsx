import React, { useEffect, useRef, useState } from 'react';
import { Mail, X } from 'lucide-react';
import { api } from '../api';
import type { AlertImportResult } from '../types';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface Props {
  onClose: () => void;
  onImported: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function ImportAlertModal({ onClose, onImported, notify }: Props) {
  const [rawContent, setRawContent] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AlertImportResult | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const prevFocused = document.activeElement as HTMLElement | null;
    textareaRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const focusables = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
          (el) => el.offsetParent !== null,
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (e.shiftKey) {
          if (!active || active === first || !dialogRef.current.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !dialogRef.current.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      if (prevFocused && prevFocused.isConnected) prevFocused.focus();
    };
  }, [onClose]);

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rawContent.trim()) return;
    setLoading(true);
    try {
      const res = await api.importAlert(rawContent);
      setResult(res);
      notify(`Imported ${res.added} new job(s) from ${res.found_urls} link(s) found.`);
      if (res.added > 0) onImported();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Import failed', true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="backdrop" onClick={onClose}>
      <div ref={dialogRef} tabIndex={-1} className="modal" role="dialog" aria-modal="true" aria-label="Import Job Alert Email" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
          <h2 style={{ margin: 0, fontSize: 18, display: 'flex', alignItems: 'center', gap: 8 }}>
            <Mail size={18} /> Import Job Alert Email
          </h2>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>
        <div className="alert alert-info" style={{ marginBottom: 12 }}>
          Paste raw text or HTML from any <strong>LinkedIn, Indeed, Instahyre, Naukri, Wellfound, Cutshort</strong>, or company job-alert email. Unsubscribe/tracking links are ignored automatically, and duplicates are skipped.
        </div>
        <form onSubmit={handleImport} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="field">
            <label>Email Body (Plain Text or HTML)</label>
            <textarea
              ref={textareaRef}
              rows={8}
              value={rawContent}
              onChange={(e) => setRawContent(e.target.value)}
              placeholder="Paste email links or full HTML body here..."
              required
            />
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
            <button type="button" className="btn" onClick={onClose}>Cancel</button>
            <button type="submit" className="btn btn-primary" disabled={loading}>
              {loading ? 'Extracting...' : 'Extract & Import Jobs'}
            </button>
          </div>
        </form>

        {result && (
          <div className="card" style={{ marginTop: 14, padding: 12 }}>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>
              Found {result.found_urls} link(s): {result.added} added, {result.skipped_duplicates} duplicate(s)
            </div>
            <div style={{ maxHeight: 160, overflowY: 'auto' }}>
              {result.items.map((item, idx) => (
                <div key={idx} className="muted" style={{ marginBottom: 4 }}>
                  <strong style={{ color: item.status === 'added' ? 'var(--success)' : 'var(--text-subtle)' }}>
                    [{item.status}]
                  </strong>{' '}
                  {item.title} · {item.company_name} ({item.ats_type})
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
