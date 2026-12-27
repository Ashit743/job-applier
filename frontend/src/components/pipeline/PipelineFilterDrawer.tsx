import { useEffect } from 'react';
import { X } from 'lucide-react';
import { ATS_TYPES, JOB_STATUSES } from '../../types';
import { getAtsLabel, getStatusMeta } from '../../utils/jobMeta';
import type { AiVerdictFilter, FreshnessFilter } from '../../hooks/useJobFilters';

interface PipelineFilterDrawerProps {
  tierFilter: string;
  onTierFilterChange: (v: string) => void;
  aiVerdictFilter: AiVerdictFilter;
  onAiVerdictFilterChange: (v: AiVerdictFilter) => void;
  workModeFilter: string;
  onWorkModeFilterChange: (v: string) => void;
  freshnessFilter: FreshnessFilter;
  onFreshnessFilterChange: (v: FreshnessFilter) => void;
  atsFilter: string;
  onAtsFilterChange: (v: string) => void;
  statusFilter: string;
  onStatusFilterChange: (v: string) => void;
  sortBy: string;
  onSortByChange: (v: string) => void;
  stretch6yOnly: boolean;
  onStretch6yOnlyChange: (v: boolean) => void;
  stretchCount: number;
  comp25Only: boolean;
  onComp25OnlyChange: (v: boolean) => void;
  fullJdOnly: boolean;
  onFullJdOnlyChange: (v: boolean) => void;
  capPerCompany: boolean;
  onCapPerCompanyChange: (v: boolean) => void;
  capActive: boolean;
  collapsedByCompany: number;
  checkingLiveness: boolean;
  onRecheckLiveness: () => void;
  visibleCount: number;
  totalCount: number;
  hasActiveFilters: boolean;
  onReset: () => void;
  onClose: () => void;
  triggerRef?: React.RefObject<HTMLButtonElement>;
}

export function PipelineFilterDrawer({
  tierFilter,
  onTierFilterChange,
  aiVerdictFilter,
  onAiVerdictFilterChange,
  workModeFilter,
  onWorkModeFilterChange,
  freshnessFilter,
  onFreshnessFilterChange,
  atsFilter,
  onAtsFilterChange,
  statusFilter,
  onStatusFilterChange,
  sortBy,
  onSortByChange,
  stretch6yOnly,
  onStretch6yOnlyChange,
  stretchCount,
  comp25Only,
  onComp25OnlyChange,
  fullJdOnly,
  onFullJdOnlyChange,
  capPerCompany,
  onCapPerCompanyChange,
  capActive,
  collapsedByCompany,
  checkingLiveness,
  onRecheckLiveness,
  visibleCount,
  totalCount,
  hasActiveFilters,
  onReset,
  onClose,
  triggerRef,
}: PipelineFilterDrawerProps) {
  const hideEvergreen60 = freshnessFilter === 'hide60';

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
        triggerRef?.current?.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose, triggerRef]);

  return (
    <div className="filter-panel" role="region" aria-label="Advanced job filters" style={{ marginBottom: 4, flexShrink: 0 }}>
      <div className="filter-grid">
        <div className="filter-field">
          <label htmlFor="flt-tier">Company Tier</label>
          <select id="flt-tier" value={tierFilter} onChange={(e) => onTierFilterChange(e.target.value)}>
            <option value="">All Tiers</option>
            <option value="gcc">GCC Only</option>
            <option value="established_product">Established Product</option>
            <option value="early_or_unverified">Early / Unverified</option>
            <option value="service">Service / Blocked</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-ai">AI Verdict</label>
          <select id="flt-ai" value={aiVerdictFilter} onChange={(e) => onAiVerdictFilterChange(e.target.value as AiVerdictFilter)}>
            <option value="">Use Hide toggle</option>
            <option value="match">AI: Match Only</option>
            <option value="unverified">Unverified Only</option>
            <option value="mismatch">AI: Mismatch Only</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-mode">Work Mode</label>
          <select id="flt-mode" value={workModeFilter} onChange={(e) => onWorkModeFilterChange(e.target.value)}>
            <option value="">Any Mode</option>
            <option value="hybrid">Hybrid</option>
            <option value="onsite">Onsite</option>
            <option value="remote">Remote</option>
            <option value="unknown">Unknown</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-fresh">Freshness</label>
          <select id="flt-fresh" value={freshnessFilter} onChange={(e) => onFreshnessFilterChange(e.target.value as FreshnessFilter)}>
            <option value="">Any Freshness</option>
            <option value="3d">Fresh ≤3d</option>
            <option value="7d">Recent ≤7d</option>
            <option value="hide60">≤60d (Hide evergreen)</option>
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-src">ATS Platform</label>
          <select id="flt-src" value={atsFilter} onChange={(e) => onAtsFilterChange(e.target.value)}>
            <option value="">All Platforms</option>
            {ATS_TYPES.map((a) => (
              <option key={a} value={a}>{getAtsLabel(a)}</option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-status">Status</label>
          <select id="flt-status" value={statusFilter} onChange={(e) => onStatusFilterChange(e.target.value)}>
            <option value="">All Statuses</option>
            {JOB_STATUSES.map((s) => (
              <option key={s} value={s}>{getStatusMeta(s).label}</option>
            ))}
          </select>
        </div>
        <div className="filter-field">
          <label htmlFor="flt-sort">Sort</label>
          <select
            id="flt-sort"
            value={sortBy}
            onChange={(e) => onSortByChange(e.target.value)}
            title="Chance sorts by acceptance_score (match + YOE + freshness + direct ATS + comp tier)"
          >
            <option value="acceptability_desc">Best Chance</option>
            <option value="score_desc">Highest Fit</option>
            <option value="updated_desc">Recently Updated</option>
            <option value="discovered_desc">Newest Discovered</option>
            <option value="company_asc">Company A–Z</option>
          </select>
        </div>
      </div>
      <div className="filter-footer">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <label className={`toggle-chip ${hideEvergreen60 ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input
              type="checkbox"
              checked={hideEvergreen60}
              onChange={(e) => onFreshnessFilterChange(e.target.checked ? 'hide60' : '')}
            />
            ≤60d
          </label>
          <label
            className={`toggle-chip ${capPerCompany ? 'active' : ''} ${!capActive && capPerCompany ? 'disabled' : ''}`}
            title={
              capActive
                ? `Up to 3 roles per company inline${collapsedByCompany > 0 ? ` — ${collapsedByCompany} collapsed.` : '.'}`
                : 'Clear search and sort by Best Chance or Highest Fit to enable Cap 3 / co.'
            }
            style={{ height: 30, minHeight: 28 }}
          >
            <input
              type="checkbox"
              checked={capPerCompany}
              onChange={(e) => onCapPerCompanyChange(e.target.checked)}
            />
            Cap 3 / co
          </label>
          <label className={`toggle-chip ${stretch6yOnly ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={stretch6yOnly} onChange={(e) => onStretch6yOnlyChange(e.target.checked)} />
            Stretch 6y ({stretchCount})
          </label>
          <label className={`toggle-chip ${comp25Only ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={comp25Only} onChange={(e) => onComp25OnlyChange(e.target.checked)} />
            Est. ≥₹25L
          </label>
          <label className={`toggle-chip ${fullJdOnly ? 'active' : ''}`} style={{ height: 30, minHeight: 28 }}>
            <input type="checkbox" checked={fullJdOnly} onChange={(e) => onFullJdOnlyChange(e.target.checked)} />
            Full JD only
          </label>
          <button
            type="button"
            className="btn btn-sm"
            style={{ height: 30, minHeight: 28, whiteSpace: 'nowrap' }}
            disabled={checkingLiveness}
            title="Check up to 30 older (>14d) or undated active jobs via official APIs / soft-404 check"
            onClick={onRecheckLiveness}
          >
            {checkingLiveness ? 'Checking…' : 'Recheck Liveness'}
          </button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span className="muted tabular">
            Showing <strong>{visibleCount}</strong> of {totalCount} jobs
          </span>
          {hasActiveFilters && (
            <button type="button" className="btn btn-ghost btn-sm" style={{ minHeight: 28 }} onClick={onReset}>
              <X size={13} /> Reset filters
            </button>
          )}
          <button type="button" className="btn btn-sm" style={{ minHeight: 28 }} onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
