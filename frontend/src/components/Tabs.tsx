import React, { useRef } from 'react';

export interface TabItem<T extends string> {
  id: T;
  label: React.ReactNode;
  disabled?: boolean;
}

export function getTabId(prefix: string, id: string): string {
  return `${prefix}-tab-${id}`;
}

export function getTabPanelId(prefix: string, id: string): string {
  return `${prefix}-panel-${id}`;
}

interface TabBarProps<T extends string> {
  items: readonly TabItem<T>[];
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  idPrefix: string;
  className?: string;
  style?: React.CSSProperties;
}

export function TabBar<T extends string>({
  items,
  activeId,
  onChange,
  ariaLabel,
  idPrefix,
  className = 'tabs',
  style,
}: TabBarProps<T>) {
  const btnRefs = useRef<Map<T, HTMLButtonElement>>(new Map());

  const enabledItems = items.filter((item) => !item.disabled);

  const moveFocus = (nextItem: TabItem<T> | undefined) => {
    if (!nextItem) return;
    onChange(nextItem.id);
    requestAnimationFrame(() => {
      btnRefs.current.get(nextItem.id)?.focus();
    });
  };

  const handleKeyDown = (e: React.KeyboardEvent, currentId: T) => {
    if (enabledItems.length === 0) return;
    const idx = enabledItems.findIndex((i) => i.id === currentId);
    if (idx < 0) return;

    if (e.key === 'ArrowRight') {
      e.preventDefault();
      moveFocus(enabledItems[(idx + 1) % enabledItems.length]);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      moveFocus(enabledItems[(idx - 1 + enabledItems.length) % enabledItems.length]);
    } else if (e.key === 'Home') {
      e.preventDefault();
      moveFocus(enabledItems[0]);
    } else if (e.key === 'End') {
      e.preventDefault();
      moveFocus(enabledItems[enabledItems.length - 1]);
    }
  };

  return (
    <div className={className} role="tablist" aria-label={ariaLabel} style={style}>
      {items.map((item) => {
        const isActive = item.id === activeId;
        return (
          <button
            key={item.id}
            ref={(el) => {
              if (el) btnRefs.current.set(item.id, el);
              else btnRefs.current.delete(item.id);
            }}
            type="button"
            role="tab"
            id={getTabId(idPrefix, item.id)}
            aria-selected={isActive}
            aria-controls={getTabPanelId(idPrefix, item.id)}
            tabIndex={isActive ? 0 : -1}
            disabled={item.disabled}
            className={`tab-btn ${isActive ? 'active' : ''}`}
            onClick={() => onChange(item.id)}
            onKeyDown={(e) => handleKeyDown(e, item.id)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
