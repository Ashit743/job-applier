import { useEffect, useMemo, useRef } from 'react';
import { ChevronDown } from 'lucide-react';
import type { SourceFacet } from '../../types';

interface SourcesPopoverProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sourceFacets: SourceFacet[];
  selectedSources: string[];
  onSelectedSourcesChange: (next: string[]) => void;
  containerRef: React.RefObject<HTMLDivElement>;
}

export function SourcesPopover({
  open,
  onOpenChange,
  sourceFacets,
  selectedSources,
  onSelectedSourcesChange,
  containerRef,
}: SourcesPopoverProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        onOpenChange(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onOpenChange(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, onOpenChange, containerRef]);

  const groupedFacets = useMemo(() => {
    const groups = new Map<string, SourceFacet[]>();
    for (const f of sourceFacets) {
      const list = groups.get(f.group) || [];
      list.push(f);
      groups.set(f.group, list);
    }
    return Array.from(groups.entries());
  }, [sourceFacets]);

  const toggleSourceKey = (key: string) => {
    onSelectedSourcesChange(
      selectedSources.includes(key)
        ? selectedSources.filter((k) => k !== key)
        : [...selectedSources, key],
    );
  };

  const toggleSourceGroup = (items: SourceFacet[]) => {
    const keys = items.map((i) => i.key);
    const allIn = keys.every((k) => selectedSources.includes(k));
    if (allIn) {
      const drop = new Set(keys);
      onSelectedSourcesChange(selectedSources.filter((k) => !drop.has(k)));
    } else {
      onSelectedSourcesChange(Array.from(new Set([...selectedSources, ...keys])));
    }
  };

  return (
    <div ref={containerRef} style={{ position: 'relative', flexShrink: 0 }}>
      <button
        ref={triggerRef}
        type="button"
        className="btn btn-sm"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => onOpenChange(!open)}
        style={{
          height: 30,
          minHeight: 28,
          padding: '0 9px',
          fontSize: 11.5,
          whiteSpace: 'nowrap',
          ...(selectedSources.length > 0
            ? {
                background: 'var(--primary-soft)',
                color: 'var(--primary-soft-text)',
                borderColor: 'var(--primary)',
                fontWeight: 600,
              }
            : {}),
        }}
      >
        Sources{selectedSources.length > 0 ? ` (${selectedSources.length})` : ''}
        <ChevronDown size={12} aria-hidden="true" />
      </button>
      {open && (
        <div
          className="card"
          role="dialog"
          aria-label="Filter by sources"
          style={{
            position: 'absolute',
            top: 'calc(100% + 6px)',
            right: 0,
            left: 'auto',
            zIndex: 'var(--z-popover, 40)' as unknown as number,
            width: 312,
            maxHeight: 'min(380px, calc(100vh - 200px))',
            overflowY: 'auto',
            padding: '10px 12px',
            boxShadow: 'var(--rd-shadow-float)',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: 12.5 }}>Filter by Source</strong>
            <div style={{ display: 'flex', gap: 6 }}>
              {selectedSources.length > 0 && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{ padding: '0 6px', minHeight: 28, fontSize: 11.5 }}
                  onClick={() => onSelectedSourcesChange([])}
                >
                  Clear all
                </button>
              )}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ padding: '0 6px', minHeight: 28, fontSize: 11.5 }}
                onClick={() => {
                  onOpenChange(false);
                  triggerRef.current?.focus();
                }}
              >
                Done
              </button>
            </div>
          </div>
          {groupedFacets.length === 0 ? (
            <div className="muted" style={{ fontSize: 12 }}>No sources indexed yet.</div>
          ) : (
            groupedFacets.map(([group, items]) => {
              const allIn = items.every((i) => selectedSources.includes(i.key));
              return (
                <div key={group} style={{ marginBottom: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                    <span className="muted" style={{ fontSize: 'var(--text-xs)', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                      {group}
                    </span>
                    <button
                      type="button"
                      className="btn-link"
                      style={{ fontSize: 'var(--text-xs)' }}
                      onClick={() => toggleSourceGroup(items)}
                    >
                      {allIn ? 'Clear' : 'Select group'}
                    </button>
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                    {items.map((f) => (
                      <label
                        key={f.key}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          padding: '4px 6px',
                          borderRadius: 8,
                          cursor: 'pointer',
                          fontSize: 12.5,
                          background: selectedSources.includes(f.key) ? 'var(--primary-soft)' : 'transparent',
                        }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                          <input
                            type="checkbox"
                            checked={selectedSources.includes(f.key)}
                            onChange={() => toggleSourceKey(f.key)}
                          />
                          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {f.label}
                          </span>
                          {f.low_roi && (
                            <span
                              className="badge"
                              title={f.warning || 'Low ROI source compared to Direct ATS sync'}
                              style={{
                                background: 'var(--warning-soft)',
                                color: 'var(--warning)',
                                fontSize: 'var(--text-xs)',
                                padding: '1px 6px',
                                flexShrink: 0,
                              }}
                            >
                              Low ROI
                            </span>
                          )}
                        </span>
                        <span className="muted tabular" style={{ fontSize: 11.5 }}>{f.count}</span>
                      </label>
                    ))}
                  </div>
                </div>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}
