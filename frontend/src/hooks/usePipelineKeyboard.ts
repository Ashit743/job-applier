import { useEffect } from 'react';
import type { Job, JobStatus } from '../types';
import { buildReferralSearchUrl, safeHttpUrl } from '../utils/urls';

export interface UsePipelineKeyboardParams {
  active: boolean;
  suspended: boolean;
  activeJob: Job | null;
  onMoveSelectionBy: (delta: number) => void;
  onQuickStatus: (job: Job, status: JobStatus) => Promise<void>;
  onAdvanceFrom: (id: number) => void;
  onRequestMarkApplied?: (job: Job) => void;
  onMoveStatus: (id: number, status: JobStatus) => Promise<void>;
  ignoreContainers: React.RefObject<HTMLElement | null>[];
}

export function usePipelineKeyboard({
  active,
  suspended,
  activeJob,
  onMoveSelectionBy,
  onQuickStatus,
  onAdvanceFrom,
  onRequestMarkApplied,
  onMoveStatus,
  ignoreContainers,
}: UsePipelineKeyboardParams) {
  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (suspended) return;
      const openDialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
      if (
        openDialogs.some(
          (d) => !ignoreContainers.some((ref) => ref.current?.contains(d)),
        )
      ) {
        return;
      }
      const target = e.target as HTMLElement | null;
      const tag = (target?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return;

      const key = e.key.toLowerCase();
      if (key === 'j' || e.key === 'ArrowDown') {
        e.preventDefault();
        onMoveSelectionBy(1);
        return;
      }
      if (key === 'k' || e.key === 'ArrowUp') {
        e.preventDefault();
        onMoveSelectionBy(-1);
        return;
      }
      if (e.repeat || !activeJob) return;
      if (key === 's') {
        e.preventDefault();
        const isShort = activeJob.status === 'shortlisted' || activeJob.status === 'tailored';
        void onQuickStatus(activeJob, isShort ? 'discovered' : 'shortlisted').catch(() => {});
      } else if (key === 'x') {
        e.preventDefault();
        const skipId = activeJob.id;
        void onQuickStatus(activeJob, 'skipped')
          .then(() => onAdvanceFrom(skipId))
          .catch(() => {});
      } else if (key === 'a') {
        e.preventDefault();
        if (onRequestMarkApplied) onRequestMarkApplied(activeJob);
        else void onMoveStatus(activeJob.id, 'applied').catch(() => {});
      } else if (key === 'r') {
        e.preventDefault();
        const url = safeHttpUrl(
          buildReferralSearchUrl(activeJob.company_name, activeJob.enrichment?.referral_search_url),
        );
        if (url) {
          window.open(url, '_blank', 'noopener,noreferrer');
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    active,
    suspended,
    activeJob,
    onMoveSelectionBy,
    onQuickStatus,
    onAdvanceFrom,
    onRequestMarkApplied,
    onMoveStatus,
    ignoreContainers,
  ]);
}
