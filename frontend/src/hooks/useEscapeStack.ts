import { useEffect, useRef } from 'react';

type EscapeEntry = {
  id: symbol;
  handler: () => void;
};

const stack: EscapeEntry[] = [];
let listenerAttached = false;

function handleGlobalKeyDown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
  if (stack.length === 0) return;
  // Let open InlineConfirm or modal dialogs handle Escape first.
  if (document.querySelector('[data-inline-confirm-open="true"]')) return;
  if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
  const top = stack[stack.length - 1];
  if (!top) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  top.handler();
}

function attach() {
  if (listenerAttached) return;
  listenerAttached = true;
  document.addEventListener('keydown', handleGlobalKeyDown);
}

function detachIfEmpty() {
  if (!listenerAttached || stack.length > 0) return;
  listenerAttached = false;
  document.removeEventListener('keydown', handleGlobalKeyDown);
}

/**
 * Registers an Escape handler on a LIFO stack so sibling popovers/menus/drawers
 * never all dismiss on a single keypress.
 */
export function useEscapeStack(active: boolean, onEscape: () => void) {
  const onEscapeRef = useRef(onEscape);
  onEscapeRef.current = onEscape;

  useEffect(() => {
    if (!active) return;
    const entry: EscapeEntry = {
      id: Symbol('escape'),
      handler: () => onEscapeRef.current(),
    };
    stack.push(entry);
    attach();
    return () => {
      const idx = stack.indexOf(entry);
      if (idx >= 0) stack.splice(idx, 1);
      detachIfEmpty();
    };
  }, [active]);
}
