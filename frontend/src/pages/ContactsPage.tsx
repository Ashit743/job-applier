import React, { useState } from 'react';
import { Check, ExternalLink, Pencil, Plus, Trash2, X } from 'lucide-react';
import { api } from '../api';
import type { Contact } from '../types';

interface Props {
  contacts: Contact[];
  embedded?: boolean;
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

export function ContactsPage({ contacts, embedded = false, onRefresh, notify }: Props) {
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

  return (
    <div
      className={embedded ? 'rd-embedded' : undefined}
      style={{ display: 'flex', flexDirection: 'column', gap: embedded ? 14 : 18 }}
    >
      <form onSubmit={handleAdd} className="card" style={embedded ? { padding: '14px 16px' } : undefined}>
        <h3 className="card-title" style={embedded ? { fontSize: 14, marginBottom: 10 } : undefined}>
          {embedded ? 'Add Contact' : 'Add Recruiter, Hiring Manager, or Referral'}
        </h3>
        <div className="field-grid">
          <div className="field">
            <label>Name *</label>
            <input value={name} onChange={(e) => setName(e.target.value)} required />
          </div>
          <div className="field">
            <label>Company</label>
            <input value={companyName} onChange={(e) => setCompanyName(e.target.value)} />
          </div>
          <div className="field">
            <label>Role</label>
            <input value={role} onChange={(e) => setRole(e.target.value)} placeholder="Technical Recruiter" />
          </div>
          <div className="field">
            <label>Type</label>
            <select value={relType} onChange={(e) => setRelType(e.target.value)}>
              <option value="recruiter">Recruiter</option>
              <option value="hiring_manager">Hiring Manager</option>
              <option value="referral">Referral</option>
              <option value="peer">Peer</option>
              <option value="other">Other</option>
            </select>
          </div>
          <div className="field">
            <label>Email</label>
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="field">
            <label>LinkedIn URL</label>
            <input value={linkedinUrl} onChange={(e) => setLinkedinUrl(e.target.value)} />
          </div>
        </div>
        <div style={{ display: 'flex', gap: 12, marginTop: 12, alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <div className="field" style={{ flex: '1 1 240px' }}>
            <label>Notes</label>
            <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Outreach status, date, message context..." />
          </div>
          <button type="submit" className="btn btn-primary">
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
              <th style={{ width: 120 }}>Actions</th>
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
                return isEditing ? (
                  <tr key={c.id}>
                    <td>
                      <input
                        value={editDraft.name || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, name: e.target.value }))}
                        aria-label="Edit name"
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <input
                          value={editDraft.company_name || ''}
                          onChange={(e) => setEditDraft((d) => ({ ...d, company_name: e.target.value }))}
                          placeholder="Company"
                        />
                        <input
                          value={editDraft.role || ''}
                          onChange={(e) => setEditDraft((d) => ({ ...d, role: e.target.value }))}
                          placeholder="Role"
                        />
                      </div>
                    </td>
                    <td>
                      <select
                        value={editDraft.relationship_type || 'recruiter'}
                        onChange={(e) => setEditDraft((d) => ({ ...d, relationship_type: e.target.value }))}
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
                        value={editDraft.email || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, email: e.target.value }))}
                        placeholder="Email"
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <input
                        value={editDraft.notes || ''}
                        onChange={(e) => setEditDraft((d) => ({ ...d, notes: e.target.value }))}
                        placeholder="Notes"
                        aria-label="Edit notes"
                        style={{ width: '100%' }}
                      />
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 4 }}>
                        <button type="button" className="btn btn-primary btn-sm" onClick={() => saveEdit(c.id)} title="Save contact">
                          <Check size={14} />
                        </button>
                        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditingId(null)} title="Cancel edit">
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
                    <td className="muted">{c.email || '—'}</td>
                    <td className="muted">{c.notes || '—'}</td>
                    <td>
                      <div style={{ display: 'flex', gap: 4 }}>
                        {c.linkedin_url && (
                          <a href={c.linkedin_url} target="_blank" rel="noreferrer" className="btn btn-ghost btn-sm">
                            <ExternalLink size={14} />
                          </a>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          title={`Edit ${c.name}`}
                          aria-label={`Edit ${c.name}`}
                          onClick={() => startEdit(c)}
                        >
                          <Pencil size={14} />
                        </button>
                        <button
                          className="btn btn-ghost btn-sm"
                          style={{ color: 'var(--danger)' }}
                          onClick={async () => {
                            if (!window.confirm(`Delete ${c.name}?`)) return;
                            try {
                              await api.deleteContact(c.id);
                              notify('Contact deleted.');
                              onRefresh();
                            } catch (err) {
                              notify(err instanceof Error ? err.message : 'Failed to delete contact', true);
                            }
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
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
