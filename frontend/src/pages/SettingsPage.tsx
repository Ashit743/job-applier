import { useEffect, useId, useState } from 'react';
import {
  Activity,
  Ban,
  Building2,
  RefreshCw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  UserCheck,
  type LucideIcon,
} from 'lucide-react';
import type { AnswerBankItem, Company, Profile, ResumeVariant } from '../types';
import { TabBar, getTabId, getTabPanelId } from '../components/Tabs';
import { CompaniesPage } from './CompaniesPage';
import { VaultPage } from './VaultPage';
import { ConfigurationPage, type ConfigSubTab } from './ConfigurationPage';

export type SettingsSection =
  | 'sources'
  | 'watchlist'
  | 'profile'
  | 'rules'
  | 'blocklist'
  | 'regex'
  | 'quotas';

interface Props {
  section: SettingsSection;
  onSectionChange: (s: SettingsSection) => void;
  companies: Company[];
  profile: Profile | null;
  resumes: ResumeVariant[];
  answers: AnswerBankItem[];
  onRefresh: () => void;
  notify: (msg: string, isError?: boolean) => void;
}

interface RailItem {
  id: Exclude<SettingsSection, 'blocklist' | 'regex'>;
  label: string;
  description: string;
  icon: LucideIcon;
  matches: SettingsSection[];
}

const RAIL_GROUPS: Array<{ title: string; items: RailItem[] }> = [
  {
    title: 'Sourcing',
    items: [
      {
        id: 'sources',
        label: 'Sources & Sync',
        description: 'On-demand sync, search API queries, sync health logs, and rate-limit cooldowns.',
        icon: RefreshCw,
        matches: ['sources'],
      },
      {
        id: 'watchlist',
        label: 'Watchlist & ATS',
        description: 'Target companies, direct ATS board slugs, CSV bulk import, and JSON-LD discovery.',
        icon: Building2,
        matches: ['watchlist'],
      },
    ],
  },
  {
    title: 'Workspace',
    items: [
      {
        id: 'profile',
        label: 'Profile & Resumes',
        description: 'Candidate profile, matching preferences, resume variants, and reusable screening answers.',
        icon: UserCheck,
        matches: ['profile'],
      },
      {
        id: 'rules',
        label: 'Rules & Blocklist',
        description: 'Targeting knobs, YOE gates, unified blocklist, and advanced regex disqualifiers.',
        icon: SlidersHorizontal,
        matches: ['rules', 'blocklist', 'regex'],
      },
      {
        id: 'quotas',
        label: 'Quotas & Gmail',
        description: 'Read-only Gmail alert ingestion, SerpApi / JSearch usage quotas, and Gemini verifier status.',
        icon: ShieldCheck,
        matches: ['quotas'],
      },
    ],
  },
];

const SECTION_META: Record<SettingsSection, { label: string; description: string }> = {
  sources: {
    label: 'Sources & Sync',
    description: 'On-demand sync, search API queries, sync health logs, and rate-limit cooldowns.',
  },
  watchlist: {
    label: 'Watchlist & ATS',
    description: 'Target companies, direct ATS board slugs, CSV bulk import, and JSON-LD discovery.',
  },
  profile: {
    label: 'Profile & Resumes',
    description: 'Candidate profile, matching preferences, resume variants, and reusable screening answers.',
  },
  rules: {
    label: 'Rules & Blocklist',
    description: 'Runtime defaults, personal targeting knobs, YOE gates, and advanced regex disqualifiers.',
  },
  blocklist: {
    label: 'Rules & Blocklist',
    description: 'Unified DB & built-in company blocklist with precedence rules and consulting JD phrases.',
  },
  regex: {
    label: 'Rules & Blocklist',
    description: 'Targeting knobs and advanced title/JD disqualifier regexes with live dry-run testing.',
  },
  quotas: {
    label: 'Quotas & Gmail',
    description: 'Read-only Gmail alert ingestion, SerpApi / JSearch usage quotas, and Gemini verifier status.',
  },
};

function readSourcesSubTabFromHash(): 'search' | 'health' {
  const raw = window.location.hash.replace(/^#\/?/, '').trim().toLowerCase();
  const [head, sec, sub] = raw.split('?')[0].split('/');
  if (head === 'settings' && sec === 'sources' && sub === 'health') return 'health';
  if (head === 'companies' && sec === 'health') return 'health';
  return 'search';
}

export function SettingsPage({
  section,
  onSectionChange,
  companies,
  profile,
  resumes,
  answers,
  onRefresh,
  notify,
}: Props) {
  const idPrefix = useId();
  const [sourcesSubTab, setSourcesSubTab] = useState<'search' | 'health'>(() => readSourcesSubTabFromHash());
  const activeMeta = SECTION_META[section];

  useEffect(() => {
    const onHash = () => setSourcesSubTab(readSourcesSubTabFromHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const handleSourcesSubTabChange = (next: 'search' | 'health') => {
    setSourcesSubTab(next);
    const desired = next === 'health' ? '#/settings/sources/health' : '#/settings/sources';
    if (window.location.hash !== desired) {
      window.history.replaceState(null, '', desired);
    }
  };

  const handleCompaniesSubTabChange = (next: 'companies' | 'search' | 'health') => {
    if (next === 'companies') {
      onSectionChange('watchlist');
    } else {
      handleSourcesSubTabChange(next);
      if (section !== 'sources') onSectionChange('sources');
    }
  };

  const handleConfigSubTabChange = (next: ConfigSubTab) => {
    onSectionChange(next);
  };

  const watchlistedCount = companies.filter((c) => c.is_watchlisted).length;
  const isRulesGroup = section === 'rules' || section === 'blocklist' || section === 'regex';

  return (
    <div className="rd-settings">
      <nav className="rd-settings-rail" aria-label="Settings sections">
        {RAIL_GROUPS.map((group) => (
          <div key={group.title} className="rd-settings-rail-group">
            <div
              className="muted"
              style={{
                fontSize: 11,
                fontWeight: 600,
                textTransform: 'uppercase',
                letterSpacing: '0.06em',
                padding: '8px 10px 4px',
              }}
            >
              {group.title}
            </div>
            {group.items.map((item) => {
              const Icon = item.icon;
              const isActive = item.matches.includes(section);
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`rd-settings-rail-item ${isActive ? 'active' : ''}`}
                  aria-current={isActive ? 'page' : undefined}
                  onClick={() => onSectionChange(item.id)}
                >
                  <Icon size={15} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="rd-settings-pane">
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>{activeMeta.label}</h2>
            <div className="muted" style={{ fontSize: 12.5, marginTop: 2 }}>{activeMeta.description}</div>
          </div>
          {section === 'watchlist' && (
            <span className="muted tabular" style={{ fontSize: 12.5 }}>
              {companies.length} companies · {watchlistedCount} watchlisted
            </span>
          )}
        </div>

        {section === 'sources' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <TabBar
              idPrefix={`${idPrefix}-sources`}
              ariaLabel="Sources and sync views"
              activeId={sourcesSubTab}
              onChange={handleSourcesSubTabChange}
              style={{ marginBottom: 0 }}
              items={[
                {
                  id: 'search',
                  label: (
                    <>
                      <Search size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                      APIs &amp; On-Demand Sync
                    </>
                  ),
                },
                {
                  id: 'health',
                  label: (
                    <>
                      <Activity size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                      Sync Health &amp; Cooldowns
                    </>
                  ),
                },
              ]}
            />

            <div
              id={getTabPanelId(`${idPrefix}-sources`, sourcesSubTab)}
              role="tabpanel"
              aria-labelledby={getTabId(`${idPrefix}-sources`, sourcesSubTab)}
            >
              <CompaniesPage
                companies={companies}
                subTab={sourcesSubTab}
                onSubTabChange={handleCompaniesSubTabChange}
                hideHeaderTabs
                onRefresh={onRefresh}
                notify={notify}
              />
            </div>
          </div>
        )}

        {section === 'watchlist' && (
          <CompaniesPage
            companies={companies}
            subTab="companies"
            onSubTabChange={handleCompaniesSubTabChange}
            hideHeaderTabs
            onRefresh={onRefresh}
            notify={notify}
          />
        )}

        {section === 'profile' && (
          <VaultPage
            profile={profile}
            resumes={resumes}
            answers={answers}
            embedded
            onRefresh={onRefresh}
            notify={notify}
          />
        )}

        {isRulesGroup && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <TabBar<'rules' | 'blocklist'>
              idPrefix={`${idPrefix}-rules`}
              ariaLabel="Rules and blocklist views"
              activeId={section === 'blocklist' ? 'blocklist' : 'rules'}
              onChange={(next) => onSectionChange(next)}
              style={{ marginBottom: 0 }}
              items={[
                {
                  id: 'rules',
                  label: (
                    <>
                      <SlidersHorizontal size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                      Targeting &amp; Scoring
                    </>
                  ),
                },
                {
                  id: 'blocklist',
                  label: (
                    <>
                      <Ban size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                      Blocklist
                    </>
                  ),
                },
              ]}
            />

            <div
              id={getTabPanelId(`${idPrefix}-rules`, section === 'blocklist' ? 'blocklist' : 'rules')}
              role="tabpanel"
              aria-labelledby={getTabId(`${idPrefix}-rules`, section === 'blocklist' ? 'blocklist' : 'rules')}
            >
              <ConfigurationPage
                subTab={section}
                onSubTabChange={handleConfigSubTabChange}
                hideSubTabs
                foldRegexIntoRules
                onRefresh={onRefresh}
                onOpenVault={() => onSectionChange('profile')}
                onOpenCompanies={() => onSectionChange('watchlist')}
                notify={notify}
              />
            </div>
          </div>
        )}

        {section === 'quotas' && (
          <ConfigurationPage
            subTab="quotas"
            onSubTabChange={handleConfigSubTabChange}
            hideSubTabs
            onRefresh={onRefresh}
            onOpenVault={() => onSectionChange('profile')}
            onOpenCompanies={() => onSectionChange('watchlist')}
            notify={notify}
          />
        )}
      </div>
    </div>
  );
}
