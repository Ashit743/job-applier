import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, api } from '../api';

export function useVerifyJobAi(opts: {
  onUpdated: () => void | Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
}): { verifyingId: number | null; verifyJob: (jobId: number) => Promise<void> } {
  const [verifyingId, setVerifyingId] = useState<number | null>(null);
  const onUpdatedRef = useRef(opts.onUpdated);
  const notifyRef = useRef(opts.notify);
  const mountedRef = useRef(true);
  const inFlightRef = useRef<number | null>(null);

  onUpdatedRef.current = opts.onUpdated;
  notifyRef.current = opts.notify;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const verifyJob = useCallback(async (jobId: number) => {
    if (inFlightRef.current !== null) return;
    inFlightRef.current = jobId;
    if (mountedRef.current) setVerifyingId(jobId);
    try {
      const res = await api.verifyJobAi(jobId);
      const ok = Boolean(res.verdict?.is_true_match);
      notifyRef.current(
        ok ? `Gemini verified MATCH (${res.match_score}%).` : `Gemini flagged MISMATCH (${res.match_score}%).`,
        !ok,
      );
      await onUpdatedRef.current();
    } catch (err) {
      if (err instanceof ApiError && err.status === 410) {
        notifyRef.current(err.message || 'Official URL returned 404 — job marked closed.', false);
        await onUpdatedRef.current();
      } else if (err instanceof ApiError && err.status === 422) {
        notifyRef.current(err.message || 'Thin snippet (<300 chars) — Gemini skipped verification.', false);
      } else {
        notifyRef.current(err instanceof Error ? err.message : 'Gemini verification failed', true);
      }
    } finally {
      inFlightRef.current = null;
      if (mountedRef.current) setVerifyingId(null);
    }
  }, []);

  return { verifyingId, verifyJob };
}
