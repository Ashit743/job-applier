import React, { useEffect, useId, useMemo, useState } from 'react';
import { Check, ExternalLink, Globe, Pencil, Plus, RefreshCw, Sparkles, Trash2, Upload, X } from 'lucide-react';
import { api } from '../../api';
import { ATS_TYPES, type AtsType, type Company, type SyncResult } from '../../types';
import { AtsBadge } from '../StatusBadge';
import { InlineConfirm } from '../InlineConfirm';
import { formatShortDate } from '../../utils/dates';
import { formatBoardHealth, getAtsLabel } from '../../utils/jobMeta';
import { safeHttpUrl } from '../../utils/urls';

const COMPANY_PAGE_SIZE = 50;

function readHashSearchQuery(): string {
  if (typeof window === 'undefined') return '';
  const hash = window.location.hash || '';
  const qIdx = hash.indexOf('?');
  if (qIdx === -1) return '';
  const params = new URLSearchParams(hash.slice(qIdx + 1));
  return (params.get('q') || '').trim();
}

function splitInternalNoteTags(raw: string): { display: string; tags: string[] } {
  if (!raw) return { display: '', tags: [] };
  const tags: string[] = [];
  const cleaned = raw
    .replace(/\[([a-z0-9_.:-]{4,})\]/gi, (match, inner: string) => {
      if (/[_\d]/.test(inner)) {
        tags.push(match);
        return '';
      }
      return match;
    })
    .replace(/^[\s·\-;,]+|[\s·\-;,]+$/g, '')
    .replace(/\s{2,}/g, ' ')
    .trim();
  return { display: cleaned, tags };
}

interface CompanyWatchlistTabProps {
  companies: Company[];
  odRunning: boolean;
  syncAllRunning: boolean;
  onSyncAll: (filterByProfile: boolean) => void;
  onRefresh: () => void;
  onReloadSourcing: () => Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}

export function CompanyWatchlistTab({
  companies,
  odRunning,
  syncAllRunning,
  onSyncAll,
  onRefresh,
  onReloadSourcing,
  notify,
}: CompanyWatchlistTabProps) {
  const idPrefix = useId();
  const [name, setName] = useState('');
  const [atsType, setAtsType] = useState<AtsType>('greenhouse');
  const [boardSlug, setBoardSlug] = useState('');
  const [careersUrl, setCareersUrl] = useState('');
  const [notes, setNotes] = useState('');
  const [syncingId, setSyncingId] = useState<number | null>(null);
  const [filterByProfile, setFilterByProfile] = useState(true);
  const [lastResults, setLastResults] = useState<SyncResult[]>([]);
  const [editingCoId, setEditingCoId] = useState<number | null>(null);
  const [editCoDraft, setEditCoDraft] = useState<Partial<Company>>({});

  const [showAddForm, setShowAddForm] = useState(false);
  const [showBulk, setShowBulk] = useState(false);
  const [companySearch, setCompanySearch] = useState<string>(() => readHashSearchQuery());
  const [companyAtsFilter, setCompanyAtsFilter] = useState('');
  const [companyCadenceFilter, setCompanyCadenceFilter] = useState<'' | 'daily' | 'weekly'>('');
  const [companyPage, setCompanyPage] = useState(1);
  const [companyShowAll, setCompanyShowAll] = useState(false);
  const [csvText, setCsvText] = useState('name,careers_url,ats_type,board_slug,notes\n');
  const [autoDetectBulk, setAutoDetectBulk] = useState(true);

  useEffect(() => {
    const onHash = () => {
      const nextQ = readHashSearchQuery();
      if (nextQ) {
        setCompanySearch(nextQ);
        setCompanyPage(1);
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  // Single-pass ATS & cadence count Map
  const { atsCounts, dailyCount, weeklyCount } = useMemo(() => {
    const map = new Map<AtsType, number>();
    let daily = 0;
    let weekly = 0;
    for (const c of companies) {
      map.set(c.ats_type, (map.get(c.ats_type) ?? 0) + 1);
      if ((c.sync_cadence || 'daily') === 'weekly') weekly += 1;
      else daily += 1;
    }
    return { atsCounts: map, dailyCount: daily, weeklyCount: weekly };
  }, [companies]);

  const filteredCompanies = useMemo(() => {
    const q = companySearch.trim().toLowerCase();
    return companies.filter((c) => {
      if (companyAtsFilter && c.ats_type !== companyAtsFilter) return false;
      if (companyCadenceFilter && (c.sync_cadence || 'daily') !== companyCadenceFilter) return false;
      if (q) {
        return (
          c.name.toLowerCase().includes(q) ||
          c.board_slug.toLowerCase().includes(q) ||
          c.notes.toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [companies, companyAtsFilter, companyCadenceFilter, companySearch]);

  const totalCoPages = Math.max(1, Math.ceil(filteredCompanies.length / COMPANY_PAGE_SIZE));
  const safeCoPage = Math.min(companyPage, totalCoPages);
  const pagedCompanies = companyShowAll
    ? filteredCompanies
    : filteredCompanies.slice((safeCoPage - 1) * COMPANY_PAGE_SIZE, safeCoPage * COMPANY_PAGE_SIZE);

  const needsSlug =
    atsType === 'greenhouse' ||
    atsType === 'lever' ||
    atsType === 'ashby' ||
    atsType === 'smartrecruiters' ||
    atsType === 'workable' ||
    atsType === 'recruitee';

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      await api.createCompany({
        name: name.trim(),
        ats_type: atsType,
        board_slug: boardSlug.trim(),
        careers_url: careersUrl.trim(),
        is_watchlisted: true,
        notes: notes.trim(),
      });
      setName('');
      setBoardSlug('');
      setCareersUrl('');
      setNotes('');
      notify('Company added to watchlist.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Failed to add company', true);
    }
  };

  const saveEditCompany = async (id: number) => {
    if (!(editCoDraft.name || '').trim()) {
      notify('Company name is required.', true);
      return;
    }
    try {
      await api.updateCompany(id, {
        name: (editCoDraft.name || '').trim(),
        ats_type: editCoDraft.ats_type,
        board_slug: (editCoDraft.board_slug || '').trim(),
        careers_url: (editCoDraft.careers_url || '').trim(),
        notes: (editCoDraft.notes || '').trim(),
      });
      setEditingCoId(null);
      notify('Company updated.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Update failed', true);
    }
  };

  const toggleCompanyWatchlist = async (c: Company) => {
    try {
      await api.updateCompany(c.id, { is_watchlisted: !c.is_watchlisted });
      notify(`${c.name}: ${!c.is_watchlisted ? 'added to' : 'removed from'} watchlist.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Watchlist update failed', true);
    }
  };

  const toggleCompanyCadence = async (c: Company) => {
    const next: 'daily' | 'weekly' = (c.sync_cadence || 'daily') === 'weekly' ? 'daily' : 'weekly';
    try {
      await api.updateCompany(c.id, { sync_cadence: next });
      notify(`${c.name}: sync cadence set to ${next}.`);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Cadence update failed', true);
    }
  };

  const handleSyncOne = async (company: Company) => {
    setSyncingId(company.id);
    try {
      const res = await api.syncCompany(company.id, filterByProfile);
      setLastResults([res]);
      if (res.error) notify(res.error, true);
      else notify(`${res.company_name}: +${res.added} new, ${res.merged} merged, ${res.expired} closed.`);
      onRefresh();
      await onReloadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Sync failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleDiscoverAts = async (c: Company) => {
    setSyncingId(c.id);
    try {
      const res = await api.discoverCompanyAts(c.id);
      notify(res.message, !res.detected);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'ATS detection failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleCrawlJsonld = async (c: Company) => {
    setSyncingId(c.id);
    try {
      const res = await api.crawlCompanyJsonld(c.id);
      setLastResults([res]);
      if (res.error) notify(res.error, true);
      else notify(`JSON-LD crawl (${c.name}): checked ${res.fetched} page(s), +${res.added} new, ${res.merged} merged.`);
      onRefresh();
      await onReloadSourcing();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'JSON-LD crawl failed', true);
    } finally {
      setSyncingId(null);
    }
  };

  const handleBulkImport = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await api.bulkImportCompanies(csvText, autoDetectBulk);
      notify(`Imported ${res.added} company(s) (${res.skipped_duplicates} dupes, ${res.ats_detected} ATS auto-detected).`);
      setShowBulk(false);
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Bulk import failed', true);
    }
  };

  const handleDelete = async (c: Company) => {
    try {
      await api.deleteCompany(c.id);
      notify('Company removed.');
      onRefresh();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Delete failed', true);
    }
  };

  return (
    <>
      <div className="toolbar" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
        <input
          type="search"
          aria-label="Search target companies"
          style={{ flex: '1 1 180px', minWidth: 160, maxWidth: 260 }}
          placeholder="Search name or slug…"
          value={companySearch}
          onChange={(e) => {
            setCompanySearch(e.target.value);
            setCompanyPage(1);
          }}
        />
        <select
          value={companyAtsFilter}
          onChange={(e) => {
            setCompanyAtsFilter(e.target.value);
            setCompanyPage(1);
          }}
          aria-label="Filter by ATS platform"
          style={{ width: 'auto', minWidth: 124, padding: '0 26px 0 10px', fontSize: 12 }}
        >
          <option value="">Platforms ({companies.length})</option>
          {ATS_TYPES.filter((a) => (atsCounts.get(a) ?? 0) > 0).map((a) => (
            <option key={a} value={a}>
              {getAtsLabel(a)} ({atsCounts.get(a) ?? 0})
            </option>
          ))}
        </select>
        <select
          value={companyCadenceFilter}
          onChange={(e) => {
            setCompanyCadenceFilter(e.target.value as '' | 'daily' | 'weekly');
            setCompanyPage(1);
          }}
          aria-label="Filter by sync cadence"
          style={{ width: 'auto', minWidth: 108, padding: '0 26px 0 10px', fontSize: 12 }}
        >
          <option value="">Cadence</option>
          <option value="daily">Daily ({dailyCount})</option>
          <option value="weekly">Weekly ({weeklyCount})</option>
        </select>
        <button
          type="button"
          className="btn btn-sm"
          style={{ padding: '0 10px', fontSize: 12 }}
          onClick={() => onSyncAll(filterByProfile)}
          disabled={odRunning || syncingId !== null}
        >
          <RefreshCw size={13} className={syncAllRunning ? 'spin' : ''} aria-hidden="true" />
          {syncAllRunning ? 'Syncing…' : 'Sync All'}
        </button>
        <button type="button" className="btn btn-sm" style={{ padding: '0 10px', fontSize: 12 }} onClick={() => setShowBulk((v) => !v)}>
          <Upload size={13} aria-hidden="true" /> CSV
        </button>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          style={{ padding: '0 12px', fontSize: 12, whiteSpace: 'nowrap' }}
          onClick={() => setShowAddForm((v) => !v)}
        >
          <Plus size={14} aria-hidden="true" /> {showAddForm ? 'Hide Form' : 'Add Company'}
        </button>
      </div>

      {showAddForm && (
        <form onSubmit={handleAdd} className="card">
          <h3 className="card-title">Add Target Company</h3>
          <div className="field-grid">
            <div className="field">
              <label htmlFor={`${idPrefix}-co-name`}>Company Name *</label>
              <input id={`${idPrefix}-co-name`} value={name} onChange={(e) => setName(e.target.value)} placeholder="Atlassian" required />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-co-ats`}>ATS / Platform</label>
              <select id={`${idPrefix}-co-ats`} value={atsType} onChange={(e) => setAtsType(e.target.value as AtsType)}>
                {ATS_TYPES.map((a) => (
                  <option key={a} value={a}>{getAtsLabel(a)}</option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-co-slug`}>{needsSlug ? 'Board Slug (for API sync)' : 'Board Slug (optional)'}</label>
              <input
                id={`${idPrefix}-co-slug`}
                value={boardSlug}
                onChange={(e) => setBoardSlug(e.target.value)}
                placeholder={needsSlug ? 'e.g. stripe, swiggy' : 'Leave blank to auto-detect from URL'}
              />
            </div>
            <div className="field">
              <label htmlFor={`${idPrefix}-co-url`}>Careers URL</label>
              <input id={`${idPrefix}-co-url`} value={careersUrl} onChange={(e) => setCareersUrl(e.target.value)} placeholder="https://company.com/careers" />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 12, alignItems: 'flex-end', marginTop: 12, flexWrap: 'wrap' }}>
            <div className="field" style={{ flex: 1, minWidth: 200 }}>
              <label htmlFor={`${idPrefix}-co-notes`}>Notes</label>
              <input id={`${idPrefix}-co-notes`} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Referral contact, teams of interest…" />
            </div>
            <button type="submit" className="btn btn-primary">
              <Plus size={15} aria-hidden="true" /> Add Company
            </button>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5, color: 'var(--text-muted)', cursor: 'pointer' }}>
              <input type="checkbox" checked={filterByProfile} onChange={(e) => setFilterByProfile(e.target.checked)} />
              Filter by location &amp; eng roles
            </label>
          </div>
        </form>
      )}

      {showBulk && (
        <form onSubmit={handleBulkImport} className="card">
          <h3 className="card-title">Bulk Import Companies (CSV)</h3>
          <div className="field">
            <label htmlFor={`${idPrefix}-csv`}>Columns: name, careers_url, ats_type, board_slug, notes</label>
            <textarea id={`${idPrefix}-csv`} rows={5} value={csvText} onChange={(e) => setCsvText(e.target.value)} />
          </div>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 12.5 }}>
              <input type="checkbox" checked={autoDetectBulk} onChange={(e) => setAutoDetectBulk(e.target.checked)} />
              Auto-detect ATS from careers URLs (respects robots.txt)
            </label>
            <button type="submit" className="btn btn-primary btn-sm">Import CSV</button>
          </div>
        </form>
      )}

      {lastResults.length > 0 && (
        <div className="card" style={{ padding: 14 }}>
          <div className="card-title" style={{ marginBottom: 8 }}>Latest Sync Results</div>
          {lastResults.map((r) => (
            <div key={`${r.company_id}-${r.ats_type}`} className="muted" style={{ marginBottom: 4 }}>
              <strong>{r.company_name}</strong> ({r.ats_type}):{' '}
              {r.error ? (
                <span style={{ color: 'var(--danger)' }}>{r.error}</span>
              ) : (
                `fetched ${r.fetched}, +${r.added} new, ${r.merged} merged, ${r.filtered_out} filtered, ${r.expired} closed.`
              )}
            </div>
          ))}
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Company</th>
              <th scope="col">ATS</th>
              <th scope="col" className="rd-col-hide-md">Slug</th>
              <th scope="col" style={{ width: 52 }}>Jobs</th>
              <th scope="col" style={{ width: 48 }} title="Watchlisted">On</th>
              <th scope="col" style={{ width: 92 }}>Synced</th>
              <th scope="col" style={{ width: 228, whiteSpace: 'nowrap' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {pagedCompanies.length === 0 ? (
              <tr>
                <td colSpan={7} className="empty-state">No target companies match your filter.</td>
              </tr>
            ) : (
              pagedCompanies.map((c) => {
                const isEditing = editingCoId === c.id;
                if (isEditing) {
                  return (
                    <tr key={c.id}>
                      <td>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <input
                            value={editCoDraft.name || ''}
                            onChange={(e) => setEditCoDraft((d) => ({ ...d, name: e.target.value }))}
                            placeholder="Company name"
                            aria-label="Edit company name"
                          />
                          <input
                            value={editCoDraft.notes || ''}
                            onChange={(e) => setEditCoDraft((d) => ({ ...d, notes: e.target.value }))}
                            placeholder="Notes"
                            aria-label="Edit company notes"
                          />
                        </div>
                      </td>
                      <td>
                        <select
                          aria-label={`Edit ATS platform for ${c.name}`}
                          value={editCoDraft.ats_type || 'custom'}
                          onChange={(e) => setEditCoDraft((d) => ({ ...d, ats_type: e.target.value as AtsType }))}
                        >
                          {ATS_TYPES.map((a) => (
                            <option key={a} value={a}>{getAtsLabel(a)}</option>
                          ))}
                        </select>
                      </td>
                      <td className="rd-col-hide-md">
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <input
                            value={editCoDraft.board_slug || ''}
                            onChange={(e) => setEditCoDraft((d) => ({ ...d, board_slug: e.target.value }))}
                            placeholder="Board slug"
                            aria-label="Edit board slug"
                          />
                          <input
                            value={editCoDraft.careers_url || ''}
                            onChange={(e) => setEditCoDraft((d) => ({ ...d, careers_url: e.target.value }))}
                            placeholder="Careers URL"
                            aria-label="Edit careers URL"
                          />
                        </div>
                      </td>
                      <td className="tabular">{c.job_count}</td>
                      <td>
                        <input
                          type="checkbox"
                          checked={c.is_watchlisted}
                          onChange={() => void toggleCompanyWatchlist(c)}
                          aria-label={`Watchlist ${c.name}`}
                        />
                      </td>
                      <td className="muted tabular">{formatShortDate(c.last_synced_at) || '—'}</td>
                      <td>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 5, flexWrap: 'nowrap' }}>
                          <button type="button" className="btn btn-primary btn-sm" onClick={() => void saveEditCompany(c.id)} aria-label={`Save ${c.name}`} style={{ minHeight: 28, padding: '0 9px' }}>
                            <Check size={13} aria-hidden="true" /> Save
                          </button>
                          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setEditingCoId(null)} aria-label={`Cancel editing ${c.name}`} style={{ minWidth: 28, minHeight: 28, padding: '0 6px' }}>
                            <X size={13} aria-hidden="true" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                }
                const healthLabel = formatBoardHealth(c.board_health);
                const isDangerHealth = Boolean(
                  c.board_health &&
                    ['error', 'cooldown', 'slug_404', 'rate_limited_429', 'blocked_403', 'timeout_error', 'dns_error', 'parse_error'].includes(c.board_health),
                );
                const careersHref = safeHttpUrl(c.careers_url);
                const { display: noteDisplay, tags: noteTags } = splitInternalNoteTags(c.notes);

                return (
                  <tr key={c.id}>
                    <td>
                      <div style={{ fontWeight: 600 }}>{c.name}</div>
                      <div className="muted" style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 2 }}>
                        {c.board_health && (
                          <span
                            className="badge"
                            title={c.last_sync_error || (c.last_http_status ? `${c.board_health} · HTTP ${c.last_http_status}` : c.board_health)}
                            style={{
                              fontSize: 'var(--text-xs)',
                              padding: '1px 7px',
                              background:
                                c.board_health === 'healthy'
                                  ? 'var(--success-soft)'
                                  : isDangerHealth
                                    ? 'var(--danger-soft)'
                                    : c.board_health === 'ok_zero_blr'
                                      ? 'var(--warning-soft)'
                                      : 'var(--surface-alt)',
                              color:
                                c.board_health === 'healthy'
                                  ? 'var(--success)'
                                  : isDangerHealth
                                    ? 'var(--danger)'
                                    : c.board_health === 'ok_zero_blr'
                                      ? 'var(--warning)'
                                      : 'var(--text-muted)',
                            }}
                          >
                            {healthLabel}
                          </span>
                        )}
                        {c.supports_public_sync && c.board_slug && (
                          <button
                            type="button"
                            className="badge"
                            onClick={() => void toggleCompanyCadence(c)}
                            title={`Sync cadence: ${c.sync_cadence || 'daily'} — click to toggle Daily / Weekly`}
                            style={{
                              fontSize: 'var(--text-xs)',
                              padding: '1px 7px',
                              border: '1px solid var(--rd-hairline-strong)',
                              cursor: 'pointer',
                              background: (c.sync_cadence || 'daily') === 'weekly' ? 'var(--surface-alt)' : 'var(--primary-soft)',
                              color: (c.sync_cadence || 'daily') === 'weekly' ? 'var(--text-muted)' : 'var(--primary-soft-text)',
                              fontWeight: 600,
                            }}
                          >
                            {(c.sync_cadence || 'daily') === 'weekly' ? 'Weekly' : 'Daily'}
                          </button>
                        )}
                        {(c.roles_matched_ever ?? 0) > 0 && (
                          <span className="tabular">Matched: <strong>{c.roles_matched_ever}</strong></span>
                        )}
                        {noteDisplay && (
                          <span
                            title={noteTags.length > 0 ? `${noteDisplay} (${noteTags.join(' ')})` : noteDisplay}
                            style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', display: 'inline-block' }}
                          >
                            {noteDisplay}
                          </span>
                        )}
                        {noteTags.length > 0 && (
                          <span
                            className="badge rd-chip-neutral"
                            title={`Internal tag: ${noteTags.join(' ')}`}
                            style={{ fontSize: 'var(--text-xs)', padding: '1px 6px', cursor: 'help' }}
                          >
                            note
                          </span>
                        )}
                      </div>
                    </td>
                    <td><AtsBadge ats={c.ats_type} mono /></td>
                    <td className="rd-col-hide-md">
                      <code
                        title={c.board_slug || ''}
                        style={{ maxWidth: 130, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', display: 'inline-block', verticalAlign: 'middle' }}
                      >
                        {c.board_slug || '—'}
                      </code>
                    </td>
                    <td className="tabular">{c.job_count}</td>
                    <td>
                      <input
                        type="checkbox"
                        checked={c.is_watchlisted}
                        onChange={() => void toggleCompanyWatchlist(c)}
                        aria-label={`Watchlist ${c.name}`}
                      />
                    </td>
                    <td className="muted tabular">{formatShortDate(c.last_synced_at) || '—'}</td>
                    <td>
                      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'nowrap', whiteSpace: 'nowrap' }}>
                        {c.supports_public_sync && c.board_slug ? (
                          <>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() => void handleSyncOne(c)}
                              disabled={odRunning || syncingId !== null}
                              aria-label={`Sync ${c.name}`}
                              style={{ height: 28, padding: '0 8px', fontSize: 11.5 }}
                            >
                              <RefreshCw size={12} aria-hidden="true" /> {syncingId === c.id ? '…' : 'Sync'}
                            </button>
                            {c.board_health === 'slug_404' && (c.careers_url || c.website) && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                style={{ color: 'var(--warning)', height: 28, padding: '0 7px', fontSize: 11.5 }}
                                onClick={() => void handleDiscoverAts(c)}
                                disabled={odRunning || syncingId !== null}
                                title="Board returned 404/410 — re-discover migrated ATS slug"
                                aria-label={`Re-discover ATS slug for ${c.name}`}
                              >
                                <Sparkles size={12} aria-hidden="true" /> Rediscover
                              </button>
                            )}
                          </>
                        ) : (
                          (c.careers_url || c.website) && (
                            <>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => void handleDiscoverAts(c)}
                                disabled={odRunning || syncingId !== null}
                                title="Auto-detect ATS from careers page"
                                aria-label={`Detect ATS for ${c.name}`}
                                style={{ height: 28, padding: '0 7px', fontSize: 11.5 }}
                              >
                                <Sparkles size={12} aria-hidden="true" /> Detect
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => void handleCrawlJsonld(c)}
                                disabled={odRunning || syncingId !== null}
                                title="Polite sitemap + JobPosting JSON-LD crawl"
                                aria-label={`Crawl JSON-LD for ${c.name}`}
                                style={{ height: 28, padding: '0 7px', fontSize: 11.5 }}
                              >
                                <Globe size={12} aria-hidden="true" /> JSON-LD
                              </button>
                            </>
                          )
                        )}
                        {careersHref && (
                          <a
                            href={careersHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn btn-ghost btn-sm"
                            title={`Open ${c.name} careers page`}
                            aria-label={`Open ${c.name} careers page`}
                            style={{ width: 28, height: 28, padding: 0 }}
                          >
                            <ExternalLink size={13} aria-hidden="true" />
                          </a>
                        )}
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          title={`Edit ${c.name}`}
                          aria-label={`Edit ${c.name}`}
                          onClick={() => {
                            setEditingCoId(c.id);
                            setEditCoDraft({
                              name: c.name,
                              ats_type: c.ats_type,
                              board_slug: c.board_slug,
                              careers_url: c.careers_url,
                              notes: c.notes,
                            });
                          }}
                          style={{ width: 28, height: 28, padding: 0 }}
                        >
                          <Pencil size={13} aria-hidden="true" />
                        </button>
                        <InlineConfirm
                          label={<Trash2 size={13} aria-hidden="true" />}
                          confirmLabel="Remove"
                          cancelLabel="Cancel"
                          variant="ghost"
                          size="sm"
                          ariaLabel={`Remove ${c.name}`}
                          title={`Remove ${c.name}`}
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

      {filteredCompanies.length > COMPANY_PAGE_SIZE && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginTop: 8, fontSize: 12.5 }}>
          <span className="muted tabular">
            {companyShowAll
              ? `Showing all ${filteredCompanies.length} companies`
              : `Showing ${(safeCoPage - 1) * COMPANY_PAGE_SIZE + 1}–${Math.min(safeCoPage * COMPANY_PAGE_SIZE, filteredCompanies.length)} of ${filteredCompanies.length} · Page ${safeCoPage} of ${totalCoPages}`}
          </span>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            {!companyShowAll && (
              <>
                <button type="button" className="btn btn-sm" disabled={safeCoPage <= 1} onClick={() => setCompanyPage((p) => Math.max(1, p - 1))}>← Prev</button>
                <button type="button" className="btn btn-sm" disabled={safeCoPage >= totalCoPages} onClick={() => setCompanyPage((p) => Math.min(totalCoPages, p + 1))}>Next →</button>
              </>
            )}
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setCompanyShowAll((v) => !v)}>
              {companyShowAll ? `Paginate (${COMPANY_PAGE_SIZE}/page)` : 'Show All'}
            </button>
          </div>
        </div>
      )}
    </>
  );
}
