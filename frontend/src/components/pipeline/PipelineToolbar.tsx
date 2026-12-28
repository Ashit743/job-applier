import { useEffect, useRef } from 'react';
import { Columns2, Download, List, MoreHorizontal, SlidersHorizontal, Sparkles, Square } from 'lucide-react';
import { useSync } from '../../context/SyncContext';
import type { SourceFacet } from '../../types';
import type { QuickFilter } from '../../utils/jobFilters';
import type { JobsViewMode } from '../../pages/JobsPage';
import { SourcesPopover } from './SourcesPopover';

interface PillItem {
  id: QuickFilter;
  label: string;
  title?: string;
  secondary?: boolean;
}

interface PipelineToolbarProps {
  pills: PillItem[];
  quickFilter: QuickFilter;
  onQuickFilterChange: (q: QuickFilter) => void;
  directAtsCount: number;
  stretchCount: number;
  hiddenApplied: number;
  hiddenClosedCount: number;
  hiddenRejected: number;
  hiddenSkipped: number;
  hiddenListingClosed: number;
  geminiMeta: {
    configured: boolean;
    model: string;
    unverified_eligible_count: number;
    rpm_cap: number;
    est_minutes_remaining: number;
  } | null;
  search: string;
  onSearchChange: (v: string) => void;
  directAtsOnly: boolean;
  onDirectAtsOnlyChange: (v: boolean) => void;
  hideAiMismatch: boolean;
  onHideAiMismatchChange: (v: boolean) => void;
  mismatchCount: number;
  aiVerdictFilterActive: boolean;
  sortBy: string;
  onSortByChange: (v: string) => void;
  sourceFacets: SourceFacet[];
  selectedSources: string[];
  onSelectedSourcesChange: (v: string[]) => void;
  showSourcePopover: boolean;
  onShowSourcePopoverChange: (v: boolean) => void;
  sourcePopoverRef: React.RefObject<HTMLDivElement>;
  showFilters: boolean;
  onToggleFilters: () => void;
  filtersBtnRef?: React.RefObject<HTMLButtonElement>;
  activeExtraFilterCount: number;
  showMoreMenu: boolean;
  onShowMoreMenuChange: (v: boolean) => void;
  moreMenuRef: React.RefObject<HTMLDivElement>;
  activeView: JobsViewMode;
  onViewChange: (v: JobsViewMode) => void;
}

export function PipelineToolbar({
  pills,
  quickFilter,
  onQuickFilterChange,
  directAtsCount,
  stretchCount,
  hiddenApplied,
  hiddenClosedCount,
  hiddenRejected,
  hiddenSkipped,
  hiddenListingClosed,
  geminiMeta,
  search,
  onSearchChange,
  directAtsOnly,
  onDirectAtsOnlyChange,
  hideAiMismatch,
  onHideAiMismatchChange,
  mismatchCount,
  aiVerdictFilterActive,
  sortBy,
  onSortByChange,
  sourceFacets,
  selectedSources,
  onSelectedSourcesChange,
  showSourcePopover,
  onShowSourcePopoverChange,
  sourcePopoverRef,
  showFilters,
  onToggleFilters,
  filtersBtnRef,
  activeExtraFilterCount,
  showMoreMenu,
  onShowMoreMenuChange,
  moreMenuRef,
  activeView,
  onViewChange,
}: PipelineToolbarProps) {
  const sync = useSync();
  const moreBtnRef = useRef<HTMLButtonElement | null>(null);
  const verifyRunning = sync.geminiRunning;
  const gTask = sync.geminiTask;
  const unvCount = geminiMeta?.unverified_eligible_count ?? 0;
  const verifyPct = gTask.total > 0 ? Math.min(100, Math.round((gTask.done / gTask.total) * 100)) : 5;

  useEffect(() => {
    if (!showMoreMenu) return;
    const onDown = (e: MouseEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(e.target as Node)) {
        onShowMoreMenuChange(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onShowMoreMenuChange(false);
        moreBtnRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [showMoreMenu, moreMenuRef, onShowMoreMenuChange]);

  return (
    <div
      className="rd-split-toolbar"
      style={{ gap: 6, overflow: 'visible', position: 'relative', zIndex: 10 }}
    >
      {/* Row 1: Quick filter pills + hidden summary + compact Verify All */}
      <div
        className="quick-pills jobs-pills"
        style={{
          marginBottom: 0,
          gap: 5,
          flexWrap: 'wrap',
          rowGap: 6,
        }}
      >
        {pills.map((p) => (
          <button
            key={p.id}
            type="button"
            className={`pill-btn ${quickFilter === p.id ? 'active' : ''}`}
            title={p.title}
            aria-pressed={quickFilter === p.id}
            onClick={() => onQuickFilterChange(p.id)}
            style={{
              minHeight: 28,
              height: 28,
              padding: '0 10px',
              fontSize: 12,
              flexShrink: 0,
              ...(p.secondary && quickFilter !== p.id ? { color: 'var(--text-subtle)' } : {}),
            }}
          >
            {p.label}
          </button>
        ))}

        {(quickFilter === 'direct_ats' || quickFilter === 'stretch') && (
          <button
            type="button"
            className="pill-btn active"
            style={{ minHeight: 28, height: 28, padding: '0 10px', fontSize: 12, flexShrink: 0 }}
            onClick={() => onQuickFilterChange('recommended')}
            title="Click to return to Recommended"
          >
            {quickFilter === 'direct_ats' ? `Direct ATS (${directAtsCount})` : `Stretch 6y (${stretchCount})`} ×
          </button>
        )}

        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0, paddingLeft: 6 }}>
          {(hiddenApplied > 0 || hiddenClosedCount > 0) && (
            <span
              className="muted tabular"
              style={{ fontSize: 11.5, whiteSpace: 'nowrap' }}
              title={`Open Applications, Tracked tab, or select Status in Filters (${hiddenApplied} applied/in-progress, ${hiddenRejected} rejected/withdrawn/ghosted, ${hiddenSkipped} skipped${hiddenListingClosed > 0 ? `, ${hiddenListingClosed} listing closed` : ''})`}
            >
              {[
                hiddenApplied > 0 ? `${hiddenApplied} applied` : '',
                hiddenClosedCount > 0 ? `${hiddenClosedCount} closed` : '',
              ]
                .filter(Boolean)
                .join(' · ')}{' '}
              hidden
            </span>
          )}
          {geminiMeta?.configured &&
            (verifyRunning ? (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void sync.cancelGeminiVerify()}
                title={`Verifying ${gTask.done}/${gTask.total || '?'} (${verifyPct}%) · ≤${geminiMeta.rpm_cap} RPM — click to stop`}
                style={{ color: 'var(--danger)', whiteSpace: 'nowrap', minHeight: 28, height: 28, padding: '0 10px', fontSize: 11.5 }}
              >
                <Square size={11} aria-hidden="true" />
                <span className="tabular">
                  {gTask.done}/{gTask.total || '?'} · {verifyPct}% · Stop
                </span>
              </button>
            ) : (
              <button
                type="button"
                className={`btn btn-sm ${unvCount > 0 ? 'btn-primary' : ''}`}
                disabled={unvCount === 0}
                onClick={() => void sync.startVerifyAi(0)}
                style={{ whiteSpace: 'nowrap', minHeight: 28, height: 28, padding: '0 10px', fontSize: 11.5 }}
                title={
                  unvCount > 0
                    ? `Verifies all full-JD (≥300 chars) roles at ≤${geminiMeta.rpm_cap} RPM (~${geminiMeta.est_minutes_remaining}m).`
                    : 'All eligible full-JD roles are verified by Gemini.'
                }
              >
                <Sparkles size={12} aria-hidden="true" /> {unvCount > 0 ? `Verify All (${unvCount})` : 'All Verified'}
              </button>
            ))}
        </div>
      </div>

      {/* Row 2: Search + Direct ATS + Hide mismatches + Sort + Sources + Filters + Overflow + Split|Table */}
      <div
        className="toolbar jobs-toolbar"
        style={{ marginBottom: 0, gap: 6, flexWrap: 'wrap', overflow: 'visible' }}
      >
        <input
          type="search"
          aria-label="Search jobs by title or company"
          placeholder="Search title, company…"
          style={{ minWidth: 150, flex: '1 1 180px', maxWidth: 260, height: 30, fontSize: 12, padding: '0 11px' }}
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
        />
        <label
          className={`toggle-chip ${directAtsOnly ? 'active' : ''}`}
          title={`Show Direct ATS postings only (${directAtsCount})`}
          style={{ height: 30, minHeight: 28, padding: '0 10px', gap: 6, fontSize: 12, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={directAtsOnly}
            onChange={(e) => onDirectAtsOnlyChange(e.target.checked)}
          />
          <span>Direct ATS</span>
        </label>
        <label
          className={`toggle-chip ${hideAiMismatch ? 'active' : ''} ${aiVerdictFilterActive ? 'disabled' : ''}`}
          title={`Hide verified AI mismatch roles (${mismatchCount}). Thin (<300c) suppressed stub verdicts stay visible.`}
          style={{ height: 30, minHeight: 28, padding: '0 10px', gap: 6, fontSize: 12, flexShrink: 0 }}
        >
          <input
            type="checkbox"
            checked={hideAiMismatch}
            disabled={aiVerdictFilterActive}
            onChange={(e) => onHideAiMismatchChange(e.target.checked)}
          />
          <span>Hide mismatches</span>
          <span className="tabular" style={{ opacity: 0.78 }}>({mismatchCount})</span>
        </label>
        <select
          value={sortBy}
          onChange={(e) => onSortByChange(e.target.value)}
          aria-label="Sort jobs"
          title="Chance sorts by acceptance_score"
          style={{ width: 'auto', minWidth: 118, height: 30, fontSize: 12, padding: '0 26px 0 10px', flexShrink: 0 }}
        >
          <option value="acceptability_desc">Best Chance</option>
          <option value="score_desc">Highest Fit</option>
          <option value="updated_desc">Updated</option>
          <option value="discovered_desc">Newest</option>
          <option value="company_asc">Company A–Z</option>
        </select>

        <SourcesPopover
          open={showSourcePopover}
          onOpenChange={(next) => {
            if (next) onShowMoreMenuChange(false);
            onShowSourcePopoverChange(next);
          }}
          sourceFacets={sourceFacets}
          selectedSources={selectedSources}
          onSelectedSourcesChange={onSelectedSourcesChange}
          containerRef={sourcePopoverRef}
        />

        <button
          ref={filtersBtnRef}
          type="button"
          className="btn btn-sm"
          style={{
            height: 30,
            minHeight: 28,
            padding: '0 10px',
            fontSize: 12,
            flexShrink: 0,
            ...(showFilters || activeExtraFilterCount > 0
              ? {
                  background: 'var(--primary-soft)',
                  color: 'var(--primary-soft-text)',
                  borderColor: 'var(--primary)',
                  fontWeight: 600,
                }
              : {}),
          }}
          onClick={onToggleFilters}
          aria-expanded={showFilters}
        >
          <SlidersHorizontal size={13} aria-hidden="true" />
          Filters{activeExtraFilterCount > 0 ? ` (${activeExtraFilterCount})` : ''}
        </button>

        <div ref={moreMenuRef} style={{ position: 'relative', flexShrink: 0 }}>
          <button
            ref={moreBtnRef}
            type="button"
            className="btn btn-sm"
            aria-label="More actions"
            aria-expanded={showMoreMenu}
            aria-haspopup="menu"
            title="More actions (Export CSV)"
            onClick={() => {
              onShowSourcePopoverChange(false);
              onShowMoreMenuChange(!showMoreMenu);
            }}
            style={{ height: 30, minHeight: 28, minWidth: 30, padding: '0 6px' }}
          >
            <MoreHorizontal size={14} aria-hidden="true" />
          </button>
          {showMoreMenu && (
            <div
              className="card"
              role="menu"
              style={{
                position: 'absolute',
                top: 'calc(100% + 6px)',
                right: 0,
                zIndex: 'var(--z-popover, 40)' as unknown as number,
                minWidth: 164,
                padding: 6,
                boxShadow: 'var(--rd-shadow-float)',
              }}
            >
              <a
                href="/api/jobs/export/csv"
                role="menuitem"
                className="btn btn-ghost btn-sm"
                style={{ width: '100%', justifyContent: 'flex-start', minHeight: 30 }}
                onClick={() => onShowMoreMenuChange(false)}
              >
                <Download size={13} aria-hidden="true" /> Export CSV
              </a>
            </div>
          )}
        </div>

        <div
          className="segmented"
          role="group"
          aria-label="View mode"
          style={{ marginLeft: 'auto', flexShrink: 0, height: 30 }}
        >
          <button
            type="button"
            className={activeView === 'split' ? 'active' : ''}
            aria-pressed={activeView === 'split'}
            onClick={() => onViewChange('split')}
            style={{ padding: '0 10px', fontSize: 12 }}
          >
            <Columns2 size={13} aria-hidden="true" /> Split
          </button>
          <button
            type="button"
            className={activeView === 'table' ? 'active' : ''}
            aria-pressed={activeView === 'table'}
            onClick={() => onViewChange('table')}
            style={{ padding: '0 10px', fontSize: 12 }}
          >
            <List size={13} aria-hidden="true" /> Table
          </button>
        </div>
      </div>
    </div>
  );
}
