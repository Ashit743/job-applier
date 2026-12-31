import { useCallback, useEffect, useState } from 'react';
import type { Job } from '../types';

export function useApplyReturnPrompt(options?: {
  jobs?: Job[];
  isAlreadyApplied?: (job: Job) => boolean;
}) {
  const [pendingJob, setPendingJob] = useState<Job | null>(null);
  const [promptJob, setPromptJob] = useState<Job | null>(null);

  const trackExternalApply = useCallback((job: Job) => {
    setPendingJob(job);
    setPromptJob(null);
  }, []);

  const dismissPrompt = useCallback(() => {
    setPromptJob(null);
  }, []);

  useEffect(() => {
    if (!pendingJob) return;
    const onFocus = () => {
      const latest = options?.jobs?.find((j) => j.id === pendingJob.id) ?? pendingJob;
      const alreadyApplied = options?.isAlreadyApplied
        ? options.isAlreadyApplied(latest)
        : latest.status === 'applied';
      if (!alreadyApplied) {
        setPromptJob(latest);
      }
      setPendingJob(null);
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [pendingJob, options?.jobs, options?.isAlreadyApplied]);

  return {
    promptJob,
    trackExternalApply,
    dismissPrompt,
  };
}
