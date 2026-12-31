import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Briefcase, Building2, CornerDownLeft, Search, Zap } from 'lucide-react';
import type { Company, Job } from '../types';
import { getAtsLabel, getScoreBadgeStyle } from '../utils/jobMeta';
import { useBodyScrollLock } from './ModalSheet';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface CommandPaletteAction {
  id: string;
  group: string;
  label: string;
  sublabel?: string;
  shortcut?: string;
  onSelect: () => void;
}

interface PaletteItem {
  key: string;
  group: string;
  kind: 'action' | 'job' | 'company';
  label: string;
  sublabel?: string;
  shortcut?: string;
  badge?: string;
  badgeStyle?: React.CSSProperties;
  badgeTitle?: string;
  onSelect: () => void;
}

function matchesQuery(rawQuery: string, fields: Array<string | null | undefined>): boolean {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return true;
  const tokens = q.split(/\s+/).filter(Boolean);
  const haystack = fields.filter(Boolean).join(' ').toLowerCase();
  return tokens.every((tok) => haystack.includes(tok));
}

export function CommandPalette(props: {
  open: boolean;
  onClose: () => void;
  actions: CommandPaletteAction[];
  jobs: Job[];
  companies: Company[];
  onSelectJob: (job: Job) => void;
  onSelectCompany: (company: Company) => void;
}) {
  const { open, onClose, actions, jobs, companies, onSelectJob, onSelectCompany } = props;
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const prevFocusedRef = useRef<HTMLElement | null>(null);
  const executedRef = useRef(false);

  useBodyScrollLock(open);

  // Reset state and manage focus when opening / closing
  useEffect(() => {
    if (!open) return;
    executedRef.current = false;
    prevFocusedRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setQuery('');
    setActiveIndex(0);
    const raf = requestAnimationFrame(() => {
      inputRef.current?.focus();
    });
    return () => {
      cancelAnimationFrame(raf);
      if (!executedRef.current && prevFocusedRef.current?.isConnected) {
        prevFocusedRef.current.focus();
      }
    };
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    if (!open) return [];
    const trimmed = query.trim();
    const list: PaletteItem[] = [];

    for (const action of actions) {
      if (matchesQuery(trimmed, [action.label, action.sublabel, action.group])) {
        list.push({
          key: `action:${action.id}`,
          group: action.group || 'Actions',
          kind: 'action',
          label: action.label,
          sublabel: action.sublabel,
          shortcut: action.shortcut,
          onSelect: action.onSelect,
        });
      }
    }

    if (trimmed.length > 0) {
      let jobCount = 0;
      for (const job of jobs) {
        if (jobCount >= 6) break;
        if (matchesQuery(trimmed, [job.title, job.company_name, job.location])) {
          const chance = job.match_details?.acceptance_score ?? job.match_score;
          const scoreLabel = Number.isFinite(chance) ? `${Math.round(chance)}%` : undefined;
          list.push({
            key: `job:${job.id}`,
            group: 'Jobs',
            kind: 'job',
            label: job.title,
            sublabel: [job.company_name, job.location].filter(Boolean).join(' · '),
            badge: scoreLabel,
            badgeStyle: getScoreBadgeStyle(chance, job.match_details?.blocked),
            badgeTitle: `Chance: ${Math.round(chance)}% · Fit: ${Math.round(job.match_score)}%`,
            onSelect: () => onSelectJob(job),
          });
          jobCount += 1;
        }
      }

      let companyCount = 0;
      for (const company of companies) {
        if (companyCount >= 5) break;
        if (matchesQuery(trimmed, [company.name, company.ats_type, company.domain_tag])) {
          list.push({
            key: `company:${company.id}`,
            group: 'Companies',
            kind: 'company',
            label: company.name,
            sublabel: [
              getAtsLabel(company.ats_type),
              company.job_count > 0 ? `${company.job_count} role${company.job_count === 1 ? '' : 's'}` : '',
            ]
              .filter(Boolean)
              .join(' · '),
            onSelect: () => onSelectCompany(company),
          });
          companyCount += 1;
        }
      }
    }

    return list;
  }, [open, actions, jobs, companies, query, onSelectJob, onSelectCompany]);

  // Group preserving flat index order
  const grouped = useMemo(() => {
    const groups: Array<{ name: string; entries: Array<{ item: PaletteItem; flatIndex: number }> }> = [];
    const indexByName = new Map<string, number>();
    items.forEach((item, flatIndex) => {
      const existing = indexByName.get(item.group);
      if (existing !== undefined) {
        groups[existing].entries.push({ item, flatIndex });
      } else {
        indexByName.set(item.group, groups.length);
        groups.push({ name: item.group, entries: [{ item, flatIndex }] });
      }
    });
    return groups;
  }, [items]);

  // Reset / clamp activeIndex when query or result list changes
  useEffect(() => {
    if (!open) return;
    setActiveIndex((prev) => {
      if (items.length === 0) return 0;
      return prev >= items.length ? 0 : prev;
    });
  }, [items.length, open]);

  // Keep active item visible inside scroll container
  useEffect(() => {
    if (!open || items.length === 0) return;
    const el = itemRefs.current[activeIndex];
    if (el) {
      el.scrollIntoView({ block: 'nearest' });
    }
  }, [activeIndex, items.length, open]);

  if (!open) return null;

  const executeItem = (item: PaletteItem) => {
    executedRef.current = true;
    item.onSelect();
    onClose();
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key === 'Tab' && dialogRef.current) {
      const focusables = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => el.offsetParent !== null || el.getClientRects().length > 0,
      );
      if (focusables.length === 0) {
        e.preventDefault();
        return;
      }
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
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (items.length === 0) return;
      setActiveIndex((prev) => (prev + 1) % items.length);
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (items.length === 0) return;
      setActiveIndex((prev) => (prev - 1 + items.length) % items.length);
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      const target = items[activeIndex];
      if (target) executeItem(target);
    }
  };

  const activeItem = items[activeIndex];
  const listboxId = 'rd-palette-listbox';

  return (
    <div
      className="rd-palette-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        className="rd-palette"
        role="dialog"
        aria-modal="true"
        aria-label="Command Palette"
        onKeyDown={handleKeyDown}
      >
        <div className="rd-palette-input-wrap">
          <Search size={17} aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            className="rd-palette-input"
            placeholder="Search commands, jobs, or companies…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
            }}
            role="combobox"
            aria-expanded="true"
            aria-controls={listboxId}
            aria-autocomplete="list"
            aria-activedescendant={activeItem ? `rd-palette-opt-${activeIndex}` : undefined}
            spellCheck={false}
            autoComplete="off"
          />
          <kbd className="rd-palette-kbd">Esc</kbd>
        </div>

        <div id={listboxId} className="rd-palette-list" role="listbox" aria-label="Results">
          {items.length === 0 ? (
            <div className="rd-empty">
              <span>No matching commands, jobs, or companies.</span>
              <span className="rd-muted">Try a shorter keyword or press Esc to close.</span>
            </div>
          ) : (
            grouped.map((group) => (
              <div key={group.name} role="group" aria-label={group.name}>
                <div className="rd-palette-group">{group.name}</div>
                {group.entries.map(({ item, flatIndex }) => {
                  const isActive = flatIndex === activeIndex;
                  return (
                    <button
                      key={item.key}
                      id={`rd-palette-opt-${flatIndex}`}
                      ref={(el) => {
                        itemRefs.current[flatIndex] = el;
                      }}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      className={`rd-palette-item${isActive ? ' active' : ''}`}
                      onMouseEnter={() => setActiveIndex(flatIndex)}
                      onClick={() => executeItem(item)}
                    >
                      <span className="rd-palette-item-main">
                        <span className="rd-palette-item-icon" aria-hidden="true">
                          {item.kind === 'job' ? (
                            <Briefcase size={15} />
                          ) : item.kind === 'company' ? (
                            <Building2 size={15} />
                          ) : (
                            <Zap size={15} />
                          )}
                        </span>
                        <span className="rd-palette-item-text">
                          <span className="rd-palette-item-label">{item.label}</span>
                          {item.sublabel && <span className="rd-palette-item-sub">{item.sublabel}</span>}
                        </span>
                      </span>
                      <span className="rd-palette-item-meta">
                        {item.badge && (
                          <span className="rd-score-muted" style={item.badgeStyle} title={item.badgeTitle}>
                            {item.badge}
                          </span>
                        )}
                        {item.shortcut && <kbd className="rd-palette-kbd">{item.shortcut}</kbd>}
                      </span>
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="rd-palette-footer">
          <div className="rd-palette-hints">
            <span className="rd-palette-hint">
              <kbd className="rd-palette-kbd">↑</kbd>
              <kbd className="rd-palette-kbd">↓</kbd>
              Navigate
            </span>
            <span className="rd-palette-hint">
              <kbd className="rd-palette-kbd">
                <CornerDownLeft size={10} aria-hidden="true" />
              </kbd>
              Open
            </span>
            <span className="rd-palette-hint">
              <kbd className="rd-palette-kbd">Esc</kbd>
              Close
            </span>
          </div>
          <span className="tabular">{items.length} results</span>
        </div>
      </div>
    </div>
  );
}
