import React, { useId, useState } from 'react';
import { Mail } from 'lucide-react';
import { api } from '../api';
import type { AlertImportResult } from '../types';
import { getAtsLabel } from '../utils/jobMeta';
import { ModalSheet } from './ModalSheet';

interface Props {
  onClose: () => void;
  onImported: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function ImportAlertModal({ onClose, onImported, notify }: Props) {
  const formId = useId();
  const textareaId = useId();
  const [rawContent, setRawContent] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AlertImportResult | null>(null);

  const handleClose = () => {
    if (!loading) onClose();
  };

  const handleImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loading || !rawContent.trim()) return;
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
    <ModalSheet
      open={true}
      onClose={handleClose}
      size="md"
      title={
        <span className="rd-sheet-title-icon">
          <Mail size={17} aria-hidden="true" />
          Import Job Alert Email
        </span>
      }
      subtitle="Extract job links from pasted plain text or HTML alert emails."
      footer={
        <div className="rd-sheet-actions-right">
          <button type="button" className="btn btn-sm" onClick={handleClose} disabled={loading}>
            Cancel
          </button>
          <button type="submit" form={formId} className="btn btn-primary btn-sm" disabled={loading}>
            {loading ? 'Extracting…' : 'Extract & Import Jobs'}
          </button>
        </div>
      }
    >
      <div className="alert alert-info">
        Paste raw text or HTML from any <strong>LinkedIn, Indeed, Instahyre, Naukri, Wellfound, Cutshort</strong>, or
        company job-alert email. Unsubscribe/tracking links are ignored automatically, and duplicates are skipped.
      </div>

      <form id={formId} onSubmit={handleImport} className="rd-compact-form">
        <div className="rd-sheet-field">
          <label htmlFor={textareaId}>Email Body (Plain Text or HTML)</label>
          <textarea
            id={textareaId}
            data-autofocus
            rows={8}
            value={rawContent}
            onChange={(e) => setRawContent(e.target.value)}
            placeholder="Paste email links or full HTML body here..."
            disabled={loading}
            required
          />
        </div>
      </form>

      {result && (
        <div className="rd-card">
          <div style={{ fontWeight: 600, marginBottom: 6 }}>
            Found {result.found_urls} link(s): {result.added} added, {result.skipped_duplicates} duplicate(s)
          </div>
          <div style={{ maxHeight: 160, overflowY: 'auto' }}>
            {result.items.map((item, idx) => (
              <div key={`${item.id ?? 'row'}-${idx}`} className="muted" style={{ marginBottom: 4 }}>
                <strong style={{ color: item.status === 'added' ? 'var(--success)' : 'var(--text-subtle)' }}>
                  [{item.status}]
                </strong>{' '}
                {item.title} · {item.company_name} ({getAtsLabel(item.ats_type)})
              </div>
            ))}
          </div>
        </div>
      )}
    </ModalSheet>
  );
}
