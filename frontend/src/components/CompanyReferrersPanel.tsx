import React, { useId, useState } from 'react';
import { Copy, ExternalLink, Plus, UserPlus, Users, X } from 'lucide-react';
import { api } from '../api';
import type { Contact, Job } from '../types';
import { buildReferralDmTemplate, copyTextToClipboard } from '../utils/referral';
import { buildReferralSearchUrl, safeHttpUrl, safeMailtoHref } from '../utils/urls';

export interface CompanyReferrersPanelProps {
  job: Pick<Job, 'id' | 'company_id' | 'company_name' | 'title' | 'enrichment'>;
  contacts: Contact[];
  onSaved: () => void | Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
  defaultShowForm?: boolean;
  onClose?: () => void;
  showCopyDm?: boolean;
  allowQuickStub?: boolean;
  compact?: boolean;
}

export function CompanyReferrersPanel({
  job,
  contacts,
  onSaved,
  notify,
  defaultShowForm = false,
  onClose,
  showCopyDm = true,
  allowQuickStub = false,
  compact = false,
}: CompanyReferrersPanelProps) {
  const idPrefix = useId();
  const [showForm, setShowForm] = useState(defaultShowForm);
  const [name, setName] = useState('');
  const [role, setRole] = useState('');
  const [relType, setRelType] = useState('referral');
  const [email, setEmail] = useState('');
  const [linkedinUrl, setLinkedinUrl] = useState('');
  const [saving, setSaving] = useState(false);

  const referralHref = safeHttpUrl(
    buildReferralSearchUrl(job.company_name, job.enrichment?.referral_search_url),
  );

  const handleCopyDm = async () => {
    const ok = await copyTextToClipboard(buildReferralDmTemplate(job));
    if (ok) notify('Referral DM template copied to clipboard.');
    else notify('Could not copy DM template.', true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    const cleanName = name.trim();
    const cleanLinkedin = linkedinUrl.trim();
    const cleanEmail = email.trim();
    if (!allowQuickStub && !cleanName) {
      notify('Enter a referrer name.', true);
      return;
    }
    if (cleanLinkedin && !safeHttpUrl(cleanLinkedin)) {
      notify('LinkedIn URL must start with https:// or http://', true);
      return;
    }
    setSaving(true);
    try {
      await api.createContact({
        company_id: job.company_id ?? undefined,
        company_name: job.company_name,
        job_id: job.id,
        name: cleanName || `${job.company_name} Referral`,
        role: role.trim(),
        email: cleanEmail,
        linkedin_url: cleanLinkedin,
        relationship_type: relType,
      });
      setName('');
      setRole('');
      setEmail('');
      setLinkedinUrl('');
      setShowForm(false);
      notify(`Saved contact ${cleanName || 'stub'} for ${job.company_name}.`);
      await onSaved();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to save referrer', true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section
      className="rd-referrer-card"
      aria-label={`Referrers and contacts at ${job.company_name}`}
      style={compact ? { padding: '10px 12px', gap: 8 } : undefined}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          flexWrap: 'wrap',
        }}
      >
        <div
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            fontSize: 12.5,
            fontWeight: 600,
            color: 'var(--text)',
          }}
        >
          <Users size={13} aria-hidden="true" />
          <span>Referrers at {job.company_name}</span>
          {contacts.length > 0 && (
            <span className="muted tabular" style={{ fontWeight: 500 }}>
              ({contacts.length})
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          {showCopyDm && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              style={{ minHeight: 28, fontSize: 11.5, padding: '0 8px' }}
              onClick={() => void handleCopyDm()}
            >
              <Copy size={12} aria-hidden="true" /> Copy DM
            </button>
          )}
          {referralHref && (
            <a
              href={referralHref}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-sm"
              style={{ minHeight: 28, fontSize: 11.5, padding: '0 9px' }}
            >
              <ExternalLink size={12} aria-hidden="true" /> Find on LinkedIn
            </a>
          )}
          <button
            type="button"
            className="btn btn-sm"
            aria-expanded={showForm}
            onClick={() => setShowForm((v) => !v)}
            style={{ minHeight: 28, fontSize: 11.5, padding: '0 9px' }}
          >
            {showForm ? <X size={12} aria-hidden="true" /> : <UserPlus size={12} aria-hidden="true" />}
            {showForm ? 'Cancel' : 'Add Referrer'}
          </button>
          {onClose && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              aria-label="Close referrers panel"
              onClick={onClose}
              style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
            >
              <X size={13} aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      {contacts.length === 0 ? (
        <div className="muted" style={{ fontSize: 12 }}>
          No contacts saved for {job.company_name} yet. Search LinkedIn or add a referrer.
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
          {contacts.map((c) => {
            const cLinkedin = safeHttpUrl(c.linkedin_url);
            const cEmail = safeMailtoHref(c.email);
            return (
              <div
                key={c.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '6px 10px',
                  borderRadius: 'var(--radius-sm)',
                  border: '1px solid var(--border)',
                  background: 'var(--surface)',
                  fontSize: 12.5,
                  flexWrap: 'wrap',
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <strong>{c.name}</strong>
                  {c.role && <span className="muted"> · {c.role}</span>}
                  <span className="muted" style={{ textTransform: 'capitalize' }}>
                    {' '}· {c.relationship_type.replace('_', ' ')}
                  </span>
                  {c.email && (
                    <span className="muted">
                      {' '}· {cEmail ? <a href={cEmail}>{c.email}</a> : c.email}
                    </span>
                  )}
                </div>
                {cLinkedin && (
                  <a
                    href={cLinkedin}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="btn btn-ghost btn-sm"
                    style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
                    title={`Open ${c.name} on LinkedIn`}
                    aria-label={`Open ${c.name} on LinkedIn`}
                  >
                    <ExternalLink size={12} aria-hidden="true" />
                  </a>
                )}
              </div>
            );
          })}
        </div>
      )}

      {showForm && (
        <form
          onSubmit={(e) => void handleSubmit(e)}
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))',
            gap: 8,
            alignItems: 'end',
            paddingTop: 8,
            borderTop: '1px solid var(--border)',
          }}
        >
          <div className="field">
            <label htmlFor={`${idPrefix}-name`}>
              Name{allowQuickStub ? '' : ' *'}
            </label>
            <input
              id={`${idPrefix}-name`}
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={allowQuickStub ? 'Full name (optional)' : 'Full name'}
              required={!allowQuickStub}
              style={{ height: 32, fontSize: 12 }}
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-role`}>Role</label>
            <input
              id={`${idPrefix}-role`}
              type="text"
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="SDE-3 / EM"
              style={{ height: 32, fontSize: 12 }}
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-type`}>Type</label>
            <select
              id={`${idPrefix}-type`}
              value={relType}
              onChange={(e) => setRelType(e.target.value)}
              style={{ height: 32, fontSize: 12 }}
            >
              <option value="referral">Referral</option>
              <option value="hiring_manager">Hiring Manager</option>
              <option value="recruiter">Recruiter</option>
              <option value="peer">Peer</option>
              <option value="other">Other</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-email`}>Email</label>
            <input
              id={`${idPrefix}-email`}
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.com"
              style={{ height: 32, fontSize: 12 }}
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-linkedin`}>LinkedIn URL</label>
            <input
              id={`${idPrefix}-linkedin`}
              type="url"
              value={linkedinUrl}
              onChange={(e) => setLinkedinUrl(e.target.value)}
              placeholder="https://linkedin.com/in/..."
              style={{ height: 32, fontSize: 12 }}
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary btn-sm"
            style={{ height: 32, minHeight: 32, whiteSpace: 'nowrap' }}
            disabled={saving || (!allowQuickStub && !name.trim())}
          >
            <Plus size={13} aria-hidden="true" /> {saving ? 'Saving…' : 'Save'}
          </button>
        </form>
      )}
    </section>
  );
}
