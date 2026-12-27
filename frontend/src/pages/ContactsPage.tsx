import React, { useId, useState } from 'react';
import { Check, ExternalLink, Pencil, Plus, Trash2, X } from 'lucide-react';
import { api } from '../api';
import type { Contact } from '../types';
import { InlineConfirm } from '../components/InlineConfirm';
import { safeHttpUrl, safeMailtoHref } from '../utils/urls';

interface Props {
  contacts: Contact[];
  embedded?: boolean;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function ContactsPage({ contacts, embedded = false, onRefresh, notify }: Props) {
  const idPrefix = useId();
  const [name, setName] = useState('');
  const [companyName, setCompanyName] = useState('');
  const [role, setRole] = useState('');
  const [email, setEmail] = useState('');
  const [linkedinUrl, setLinkedinUrl] = useState('');
  const [relType, setRelType] = useState('recruiter');
  const [notes, setNotes] = useState('');

  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<Partial<Contact>>({});

  const startEdit = (c: Contact) => {
    setEditingId(c.id);
    setEditDraft({
      name: c.name,
      company_name: c.company_name,
      role: c.role,
      relationship_type: c.relationship_type,
      email: c.email,
      linkedin_url: c.linkedin_url,
      notes: c.notes,
    });
  };

  const saveEdit = async (id: number) => {
    if (!(editDraft.name || '').trim()) {
      notify('Contact name is required.', true);
      return;
    }
    try {
      await api.updateContact(id, {
        name: (editDraft.name || '').trim(),
        company_name: (editDraft.company_name || '').trim(),
        role: (editDraft.role || '').trim(),
        relationship_type: editDraft.relationship_type || 'recruiter',
        email: (editDraft.email || '').trim(),
        linkedin_url: (editDraft.linkedin_url || '').trim(),
        notes: (editDraft.notes || '').trim(),
      });
      setEditingId(null);
      notify('Contact updated.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to update contact', true);
    }
  };

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      await api.createContact({
        name: name.trim(),
        company_name: companyName.trim(),
        role: role.trim(),
        email: email.trim(),
        linkedin_url: linkedinUrl.trim(),
        relationship_type: relType,
        notes: notes.trim(),
      });
      setName('');
      setCompanyName('');
      setRole('');
      setEmail('');
      setLinkedinUrl('');
      setNotes('');
      notify('Contact saved.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add contact', true);
    }
  };

  const handleDelete = async (c: Contact) => {
    try {
      await api.deleteContact(c.id);
      notify('Contact deleted.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to delete contact', true);
    }
  };

  return (
    <div
      className={embedded ? 'rd-embedded' : undefined}
      style={{ display: 'flex', flexDirection: 'column', gap: embedded ? 14 : 18 }}
    >
      <style>{`
        .rd-contact-row-1 {
          display: grid;
          grid-template-columns: repeat(4, minmax(0, 1fr));
          gap: 12px;
        }
        .rd-contact-row-2 {
          display: grid;
          grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.4fr) auto;
          gap: 12px;
          align-items: end;
          margin-top: 12px;
        }
        @media (max-width: 960px) {
          .rd-contact-row-1,
          .rd-contact-row-2 {
            grid-template-columns: repeat(2, minmax(0, 1fr));
          }
        }
        @media (max-width: 560px) {
          .rd-contact-row-1,
          .rd-contact-row-2 {
            grid-template-columns: minmax(0, 1fr);
          }
        }
      `}</style>
      <form onSubmit={handleAdd} className="card" style={embedded ? { padding: '14px 16px' } : undefined}>
        <h3 className="card-title" style={embedded ? { fontSize: 14, marginBottom: 10 } : undefined}>
          {embedded ? 'Add Contact' : 'Add Recruiter, Hiring Manager, or Referral'}
        </h3>
        <div className="rd-contact-row-1">
          <div className="field">
            <label htmlFor={`${idPrefix}-name`}>Name *</label>
            <input
              id={`${idPrefix}-name`}
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              autoComplete="off"
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-company`}>Company</label>
            <input
              id={`${idPrefix}-company`}
              value={companyName}
              onChange={(e) => setCompanyName(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-role`}>Role</label>
            <input
              id={`${idPrefix}-role`}
              value={role}
              onChange={(e) => setRole(e.target.value)}
              placeholder="Technical Recruiter"
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-type`}>Type</label>
            <select id={`${idPrefix}-type`} value={relType} onChange={(e) => setRelType(e.target.value)}>
              <option value="recruiter">Recruiter</option>
              <option value="hiring_manager">Hiring Manager</option>
              <option value="referral">Referral</option>
              <option value="peer">Peer</option>
              <option value="other">Other</option>
            </select>
          </div>
        </div>
        <div className="rd-contact-row-2">
          <div className="field">
            <label htmlFor={`${idPrefix}-email`}>Email</label>
            <input
              id={`${idPrefix}-email`}
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="off"
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-linkedin`}>LinkedIn URL</label>
            <input
              id={`${idPrefix}-linkedin`}
              value={linkedinUrl}
              onChange={(e) => setLinkedinUrl(e.target.value)}
              placeholder="https://linkedin.com/in/..."
            />
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-notes`}>Notes</label>
            <input
              id={`${idPrefix}-notes`}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Outreach status, date, message context..."
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            style={{ height: 'var(--control-h)', whiteSpace: 'nowrap' }}
          >
            <Plus size={15} /> Add Contact
          </button>
        </div>
      </form>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Contact</th>
              <th>Company / Role</th>
              <th>Type</th>
              <th>Email</th>
              <th>Notes</th>
              <th style={{ width: 136 }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {contacts.length === 0 ? (
              <tr>
                <td colSpan={6} className="empty-state">No contacts tracked yet.</td>
              </tr>
            ) : (
              contacts.map((c) => {
                const isEditing = editingId === c.id;
                const linkedinHref = safeHttpUrl(c.linkedin_url);
                const emailHref = safeMailtoHref(c.email);
                return isEditing ? (
                  <tr key={c.id}>
                    <td>
                      <input
                        value={editDraft.name || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, name: e.target.value }))}
                        aria-label={`Edit name for ${c.name}`}
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <input
                          value={editDraft.company_name || ''}
                          onChange={(e) => setEditDraft((d) => ({ ...d, company_name: e.target.value }))}
                          placeholder="Company"
                          aria-label={`Edit company for ${c.name}`}
                        />
                        <input
                          value={editDraft.role || ''}
                          onChange={(e) => setEditDraft((d) => ({ ...d, role: e.target.value }))}
                          placeholder="Role"
                          aria-label={`Edit role for ${c.name}`}
                        />
                      </div>
                    </td>
                    <td>
                      <select
                        value={editDraft.relationship_type || 'recruiter'}
                        onChange={(e) => setEditDraft((d) => ({ ...d, relationship_type: e.target.value }))}
                        aria-label={`Edit relationship type for ${c.name}`}
                      >
                        <option value="recruiter">Recruiter</option>
                        <option value="hiring_manager">Hiring Manager</option>
                        <option value="referral">Referral</option>
                        <option value="peer">Peer</option>
                        <option value="other">Other</option>
                      </select>
                    </td>
                    <td>
                      <input
                        type="email"
                        value={editDraft.email || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, email: e.target.value }))}
                        placeholder="Email"
                        aria-label={`Edit email for ${c.name}`}
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <input
                        value={editDraft.notes || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, notes: e.target.value }))}
                        placeholder="Notes"
                        aria-label={`Edit notes for ${c.name}`}
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 4 }}>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => void saveEdit(c.id)}
                          title="Save contact"
                          aria-label={`Save edits for ${c.name}`}
                          style={{ minWidth: 28, minHeight: 28, padding: '0 8px' }}
                        >
                          <Check size={14} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setEditingId(null)}
                          title="Cancel edit"
                          aria-label={`Cancel editing ${c.name}`}
                          style={{ minWidth: 28, minHeight: 28, padding: '0 8px' }}
                        >
                          <X size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ) : (
                  <tr key={c.id}>
                    <td style={{ fontWeight: 600 }}>{c.name}</td>
                    <td>
                      <div>{c.company_name || '—'}</div>
                      <div className="muted">{c.role}</div>
                    </td>
                    <td style={{ textTransform: 'capitalize' }}>{c.relationship_type.replace('_', ' ')}</td>
                    <td className="muted">
                      {emailHref ? (
                        <a href={emailHref}>{c.email}</a>
                      ) : (
                        c.email || '—'
                      )}
                    </td>
                    <td className="muted">{c.notes || '—'}</td>
                    <td>
                      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'nowrap' }}>
                        {linkedinHref && (
                          <a
                            href={linkedinHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn btn-ghost btn-sm"
                            aria-label={`Open ${c.name} on LinkedIn`}
                            title={`Open ${c.name} on LinkedIn`}
                            style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
                          >
                            <ExternalLink size={14} />
                          </a>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          title={`Edit ${c.name}`}
                          aria-label={`Edit ${c.name}`}
                          onClick={() => startEdit(c)}
                          style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}
                        >
                          <Pencil size={14} />
                        </button>
                        <InlineConfirm
                          label={<Trash2 size={14} />}
                          confirmLabel="Delete"
                          cancelLabel="Cancel"
                          variant="ghost"
                          size="sm"
                          ariaLabel={`Delete ${c.name}`}
                          title={`Delete ${c.name}`}
                          onConfirm={() => handleDelete(c)}
                        />
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
