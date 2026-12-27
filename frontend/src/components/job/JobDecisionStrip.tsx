import { useMemo } from 'react';
import { Sparkles } from 'lucide-react';
import type { Job, ResumeVariant } from '../../types';
import { useVerifyJobAi } from '../../hooks/useVerifyJobAi';
import { isGoTrackJob } from '../../utils/jobFilters';

export const INSUFFICIENT_JD_MESSAGE =
  'Insufficient JD text — fetch or paste full JD before stack evaluation.';

const DETERMINISTIC_STACK_CLAIM_RE =
  /no\s+node\.?js|typescript.*or\s+python\s+backend\s+required|python\s+backend\s+required|hard\s+mismatch:.*(?:stack|lang|node|typescript|python|java|go|ruby|php|c#|\.net)|missing\s+(?:core|required|backend)\s+stack/i;

export function getJobJdLength(job: Job): number {
  return job.jd_len ?? (job.jd_raw || '').trim().length;
}

export function isThinJdStackClaim(text: string | null | undefined): boolean {
  if (!text) return false;
  return DETERMINISTIC_STACK_CLAIM_RE.test(text);
}

export function pickRecommendedResume(
  resumes: ResumeVariant[],
  bestStory?: string,
): ResumeVariant | null {
  if (resumes.length === 0) return null;
  if (bestStory && bestStory.trim()) {
    const storyTokens = bestStory
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter((t) => t.length >= 3);
    let best: ResumeVariant | null = null;
    let bestScore = 0;
    for (const r of resumes) {
      const hay = `${r.name} ${r.role_focus}`.toLowerCase();
      let score = 0;
      for (const tok of storyTokens) {
        if (hay.includes(tok)) score += 1;
      }
      if (score > bestScore) {
        bestScore = score;
        best = r;
      }
    }
    if (best && bestScore > 0) return best;
  }
  return resumes.find((r) => r.is_default) ?? null;
}

export interface JobDecisionStripProps {
  job: Job;
  resumes?: ResumeVariant[];
  onUpdated: () => void | Promise<void>;
  notify: (msg: string, isError?: boolean) => void;
  hideVerifyButton?: boolean;
  className?: string;
}

export function JobDecisionStrip({
  job,
  resumes = [],
  onUpdated,
  notify,
  hideVerifyButton = false,
  className,
}: JobDecisionStripProps) {
  const { verifyingId, verifyJob } = useVerifyJobAi({
    onUpdated: () => {
      void onUpdated();
    },
    notify,
  });

  const jdLen = getJobJdLength(job);
  const isThinJd = jdLen < 300;
  const isClosed = job.is_active === false;
  const isThinNonDirect = isThinJd && job.primary_apply_kind !== 'direct_ats';
  const verifying = verifyingId === job.id;

  const aiVerdict = job.match_details?.ai_verdict ?? null;
  const isGo = isGoTrackJob(job);
  const minYoe = aiVerdict?.min_yoe ?? job.match_details?.min_yoe ?? null;

  const rawVerdictText = aiVerdict?.verdict || aiVerdict?.reject_reason || '';
  const verdictSuppressed =
    isThinJd && Boolean(aiVerdict) && (
      isThinJdStackClaim(rawVerdictText) ||
      (aiVerdict?.verification_basis === 'stub_metadata' && !aiVerdict?.is_true_match)
    );

  const matchedSkills = useMemo(
    () => job.match_details?.matched_skills || [],
    [job.match_details?.matched_skills],
  );
  const missingSkills = useMemo(
    () => job.match_details?.missing_skills || [],
    [job.match_details?.missing_skills],
  );
  const preferredSkills = useMemo(() => {
    const matchedLower = new Set(matchedSkills.map((s) => s.toLowerCase()));
    const missingLower = new Set(missingSkills.map((s) => s.toLowerCase()));
    const raw = job.enrichment?.parsed_requirements?.skills_preferred || [];
    const seen = new Set<string>();
    const out: string[] = [];
    for (const s of raw) {
      const clean = (s || '').trim();
      const key = clean.toLowerCase();
      if (!clean || seen.has(key) || matchedLower.has(key) || missingLower.has(key)) continue;
      seen.add(key);
      out.push(clean);
    }
    return out;
  }, [job.enrichment?.parsed_requirements?.skills_preferred, matchedSkills, missingSkills]);

  const recommendedResume = useMemo(
    () => pickRecommendedResume(resumes, job.enrichment?.best_resume_story),
    [resumes, job.enrichment?.best_resume_story],
  );

  const compLabel = job.enrichment?.comp_band_lpa
    ? job.enrichment.comp_source === 'jd_listed'
      ? job.enrichment.comp_band_lpa
      : `Est. ${job.enrichment.comp_band_lpa}`
    : job.salary_text || '';
  const showEvergreen = Boolean(
    job.enrichment?.evergreen_risk || job.enrichment?.freshness_flag === 'evergreen_60d_plus',
  );
  const hasBadges = Boolean(
    job.enrichment?.healthcare_edge ||
    showEvergreen ||
    compLabel ||
    job.enrichment?.best_resume_story,
  );
  const hasSkills =
    !isThinJd && (matchedSkills.length > 0 || missingSkills.length > 0 || preferredSkills.length > 0);

  return (
    <section
      aria-label="Decision intelligence"
      className={className}
      style={{
        background: 'var(--surface-alt)',
        border: '1px solid var(--border)',
        borderRadius: 12,
        padding: '11px 13px',
        display: 'flex',
        flexDirection: 'column',
        gap: 9,
      }}
    >
      {/* AI Verdict line + Verify action */}
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ fontSize: 12.5, lineHeight: 1.45, flex: '1 1 200px', minWidth: 0 }}>
          {isThinJd && (!aiVerdict || verdictSuppressed) ? (
            <>
              <strong style={{ color: 'var(--warning)', marginRight: 6 }}>Thin JD</strong>
              <span style={{ color: 'var(--text)' }}>{INSUFFICIENT_JD_MESSAGE}</span>
              {minYoe !== null && (
                <span className="muted" style={{ marginLeft: 6 }}>
                  · {minYoe}+y required
                </span>
              )}
            </>
          ) : aiVerdict ? (
            <>
              <strong
                style={{
                  color: isGo
                    ? 'var(--info)'
                    : aiVerdict.is_true_match
                      ? 'var(--success)'
                      : 'var(--danger)',
                  marginRight: 6,
                }}
              >
                {isGo ? 'Go Track' : aiVerdict.is_true_match ? 'AI: Match' : 'AI: Mismatch'}
              </strong>
              <span style={{ color: 'var(--text)' }}>
                {verdictSuppressed
                  ? INSUFFICIENT_JD_MESSAGE
                  : rawVerdictText || `${aiVerdict.fit_score}% fit`}
              </span>
              {aiVerdict.verification_basis === 'stub_metadata' && !verdictSuppressed && (
                <span className="muted" style={{ marginLeft: 6 }}>
                  · Title only
                </span>
              )}
              {minYoe !== null && (
                <span className="muted" style={{ marginLeft: 6 }}>
                  · {minYoe}+y required
                </span>
              )}
            </>
          ) : (
            <span className="muted">
              Not yet verified by Gemini.
              {minYoe !== null ? ` · ${minYoe}+y required` : ''}
            </span>
          )}
        </div>

        {!hideVerifyButton && (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void verifyJob(job.id)}
            disabled={verifying || isClosed || isThinNonDirect}
            style={{ minHeight: 28, fontSize: 11.5, padding: '0 10px', whiteSpace: 'nowrap', flexShrink: 0 }}
            title={
              isClosed
                ? 'Role is closed/inactive'
                : isThinNonDirect
                  ? 'Fetch or paste a full JD (≥300 chars) first'
                  : isThinJd
                    ? 'Enriches official JD first, then runs Gemini if ≥300 chars'
                    : 'Run Gemini qualification check'
            }
          >
            <Sparkles size={12} />{' '}
            {verifying
              ? 'Verifying…'
              : aiVerdict
                ? 'Re-verify'
                : isThinNonDirect
                  ? 'Needs JD'
                  : isThinJd
                    ? 'Enrich & Verify'
                    : 'Verify'}
          </button>
        )}
      </div>

      {/* Subtle decision badges */}
      {hasBadges && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 11.5 }}>
          {job.enrichment?.healthcare_edge && (
            <span
              className="badge"
              style={{ background: 'var(--success-soft)', color: 'var(--success)', fontSize: 11 }}
              title={(job.enrichment.healthcare_terms || []).join(', ')}
            >
              Healthcare Edge
            </span>
          )}
          {showEvergreen && (
            <span
              className="badge"
              style={{ background: 'var(--warning-soft)', color: 'var(--warning)', fontSize: 11 }}
              title={job.enrichment?.evergreen_reason || 'Posted over 60 days ago'}
            >
              Evergreen &gt;60d
            </span>
          )}
          {compLabel && (
            <span
              className="badge"
              style={{
                background: job.enrichment?.est_25l_plus ? 'var(--success-soft)' : 'var(--surface)',
                color: job.enrichment?.est_25l_plus ? 'var(--success)' : 'var(--text-muted)',
                border: job.enrichment?.est_25l_plus ? 'none' : '1px solid var(--border)',
                fontSize: 11,
              }}
            >
              {compLabel}
            </span>
          )}
          {job.enrichment?.best_resume_story && (
            <span className="muted" style={{ fontSize: 11.5 }}>
              Best story:{' '}
              <strong style={{ color: 'var(--text)', fontWeight: 500 }}>
                {job.enrichment.best_resume_story}
              </strong>
              {recommendedResume ? ` (${recommendedResume.name})` : ''}
            </span>
          )}
        </div>
      )}

      {/* Skill chips + legend (suppressed on thin stubs to avoid misleading stack claims) */}
      {hasSkills && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center' }}>
            {matchedSkills.map((skill) => (
              <span key={`m-${skill}`} className="rd-skill-chip matched">
                {skill}
              </span>
            ))}
            {preferredSkills.map((skill) => (
              <span key={`p-${skill}`} className="rd-skill-chip">
                {skill}
              </span>
            ))}
            {missingSkills.map((skill) => (
              <span key={`x-${skill}`} className="rd-skill-chip missing">
                {skill}
              </span>
            ))}
          </div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              flexWrap: 'wrap',
              fontSize: 10.5,
              color: 'var(--text-subtle)',
            }}
            aria-label="Skill chip legend"
          >
            {matchedSkills.length > 0 && (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span
                  aria-hidden="true"
                  style={{ width: 7, height: 7, borderRadius: 999, background: 'var(--success)' }}
                />
                Primary matched
              </span>
            )}
            {preferredSkills.length > 0 && (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span
                  aria-hidden="true"
                  style={{
                    width: 7,
                    height: 7,
                    borderRadius: 999,
                    background: 'var(--text-subtle)',
                  }}
                />
                Secondary / preferred
              </span>
            )}
            {missingSkills.length > 0 && (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span
                  aria-hidden="true"
                  style={{ width: 7, height: 7, borderRadius: 999, background: 'var(--warning)' }}
                />
                Missing / not spotted
              </span>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
