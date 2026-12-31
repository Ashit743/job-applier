import React, { useEffect, useId, useRef } from 'react';
import { X } from 'lucide-react';

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

let activeScrollLocks = 0;
let savedBodyOverflow = '';

export function useBodyScrollLock(locked: boolean): void {
  useEffect(() => {
    if (!locked) return;
    if (activeScrollLocks === 0) {
      savedBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    activeScrollLocks += 1;
    return () => {
      activeScrollLocks = Math.max(0, activeScrollLocks - 1);
      if (activeScrollLocks === 0) {
        document.body.style.overflow = savedBodyOverflow;
      }
    };
  }, [locked]);
}

export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (el) => el.offsetParent !== null || el.getClientRects().length > 0,
  );
}

function isTopMostDialog(el: HTMLElement | null): boolean {
  if (!el) return false;
  const dialogs = document.querySelectorAll<HTMLElement>('[role="dialog"][aria-modal="true"]');
  return dialogs.length === 0 || dialogs[dialogs.length - 1] === el;
}

export interface ModalSheetProps {
  open: boolean;
  onClose: () => void;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  size?: 'sm' | 'md' | 'lg';
  footer?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  ariaLabel?: string;
}

export function ModalSheet({
  open,
  onClose,
  title,
  subtitle,
  size = 'md',
  footer,
  children,
  className,
  ariaLabel,
}: ModalSheetProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useBodyScrollLock(open);

  useEffect(() => {
    if (!open) return;
    const prevFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const raf = requestAnimationFrame(() => {
      const dialog = dialogRef.current;
      if (!dialog) return;
      const autoFocusTarget = dialog.querySelector<HTMLElement>('[data-autofocus]:not([disabled])');
      if (autoFocusTarget) {
        autoFocusTarget.focus();
        return;
      }
      const focusables = getFocusableElements(dialog);
      const bodyFocusTarget = focusables.find((el) => !el.classList.contains('rd-sheet-close'));
      (bodyFocusTarget ?? focusables[0] ?? dialog).focus();
    });

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing) return;
      const dialog = dialogRef.current;
      if (!dialog || !isTopMostDialog(dialog)) return;

      if (e.key === 'Escape') {
        if (dialog.querySelector('[data-inline-confirm-open="true"]')) {
          return;
        }
        e.preventDefault();
        e.stopPropagation();
        onCloseRef.current();
        return;
      }

      if (e.key === 'Tab') {
        const focusables = getFocusableElements(dialog);
        if (focusables.length === 0) {
          e.preventDefault();
          dialog.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (e.shiftKey) {
          if (!active || active === first || !dialog.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !dialog.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('keydown', onKeyDown, true);
      if (prevFocused && prevFocused.isConnected) {
        prevFocused.focus();
      }
    };
  }, [open]);

  if (!open) return null;

  const sheetClasses = ['rd-sheet', `rd-sheet-${size}`, className].filter(Boolean).join(' ');

  return (
    <div
      className="rd-sheet-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          onCloseRef.current();
        }
      }}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        className={sheetClasses}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-label={ariaLabel}
      >
        <div className="rd-sheet-header">
          <div className="rd-sheet-head-text">
            <h2 id={titleId} className="rd-sheet-title">
              {title}
            </h2>
            {subtitle !== undefined && subtitle !== null && subtitle !== '' && (
              <p className="rd-sheet-sub">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            className="rd-sheet-close"
            aria-label="Close"
            onClick={() => onCloseRef.current()}
          >
            <X size={17} aria-hidden="true" />
          </button>
        </div>

        <div className="rd-sheet-body">{children}</div>

        {footer !== undefined && footer !== null && <div className="rd-sheet-actions">{footer}</div>}
      </div>
    </div>
  );
}
