import React, { useEffect, useRef, useState } from 'react';

export interface InlineConfirmProps {
  label: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  onConfirm: () => void | Promise<void>;
  variant?: 'danger' | 'warning' | 'secondary' | 'ghost';
  disabled?: boolean;
  ariaLabel?: string;
  size?: 'sm' | 'md';
  className?: string;
  title?: string;
}

const VARIANT_CLASS: Record<NonNullable<InlineConfirmProps['variant']>, string> = {
  danger: 'btn-danger',
  warning: 'btn-warning',
  secondary: '',
  ghost: 'btn-ghost',
};

export function InlineConfirm({
  label,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  onConfirm,
  variant = 'danger',
  disabled = false,
  ariaLabel,
  size = 'sm',
  className,
  title,
}: InlineConfirmProps) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const groupRef = useRef<HTMLSpanElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  const mountedRef = useRef(true);
  const shouldRestoreFocusRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!confirming) {
      if (shouldRestoreFocusRef.current) {
        shouldRestoreFocusRef.current = false;
        triggerRef.current?.focus();
      }
      return;
    }
    const raf = requestAnimationFrame(() => {
      cancelRef.current?.focus();
    });
    const onPointerDown = (e: MouseEvent) => {
      if (busy) return;
      if (groupRef.current && !groupRef.current.contains(e.target as Node)) {
        setConfirming(false);
      }
    };
    window.addEventListener('mousedown', onPointerDown);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('mousedown', onPointerDown);
    };
  }, [confirming, busy]);

  const cancel = () => {
    if (busy) return;
    shouldRestoreFocusRef.current = true;
    setConfirming(false);
  };

  const handleConfirm = async () => {
    if (busy || disabled) return;
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      if (mountedRef.current) {
        setBusy(false);
        shouldRestoreFocusRef.current = true;
        setConfirming(false);
      }
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape' && !busy) {
      e.preventDefault();
      e.stopPropagation();
      cancel();
    }
  };

  const sizeClass = size === 'sm' ? 'btn-sm' : '';
  const triggerClasses = ['btn', VARIANT_CLASS[variant], sizeClass, className].filter(Boolean).join(' ');
  const confirmVariant = variant === 'ghost' ? 'btn-danger' : VARIANT_CLASS[variant] || 'btn-primary';
  const confirmClasses = ['btn', confirmVariant, sizeClass].filter(Boolean).join(' ');
  const cancelClasses = ['btn', 'btn-ghost', sizeClass].filter(Boolean).join(' ');

  if (!confirming) {
    return (
      <button
        ref={triggerRef}
        type="button"
        className={triggerClasses}
        disabled={disabled}
        aria-label={ariaLabel}
        title={title}
        onClick={() => setConfirming(true)}
      >
        {label}
      </button>
    );
  }

  return (
    <span
      ref={groupRef}
      className="rd-inline-confirm"
      data-inline-confirm-open="true"
      role="group"
      aria-label={ariaLabel ? `Confirm: ${ariaLabel}` : 'Confirm action'}
      onKeyDown={handleKeyDown}
    >
      <button
        type="button"
        className={confirmClasses}
        disabled={busy || disabled}
        onClick={() => void handleConfirm()}
      >
        {busy ? 'Working…' : confirmLabel}
      </button>
      <button
        ref={cancelRef}
        type="button"
        className={cancelClasses}
        disabled={busy}
        onClick={cancel}
      >
        {cancelLabel}
      </button>
    </span>
  );
}
