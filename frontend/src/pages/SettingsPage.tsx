import { useState } from 'react';
import {
  Activity,
  Ban,
  Building2,
  Filter,
  RefreshCw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  UserCheck,
  type LucideIcon,
} from 'lucide-react';
import type { AnswerBankItem, Company, Profile, ResumeVariant } from '../types';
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
  id: SettingsSection;
  label: string;
  description: string;
  icon: LucideIcon;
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
      },
      {
        id: 'watchlist',
        label: 'Watchlist & ATS',
        description: 'Target companies, direct ATS board slugs, CSV bulk import, and JSON-LD discovery.',
        icon: Building2,
      },
    ],
  },
  {
    title: 'You',
    items: [
      {
        id: 'profile',
        label: 'Profile & Resumes',
        description: 'Candidate profile, matching preferences, resume variants, and reusable screening answers.',
        icon: UserCheck,
      },
    ],
  },
  {
    title: 'Filtering & Scoring',
    items: [
      {
        id: 'rules',
        label: 'Targeting & Scoring',
        description: 'Runtime defaults, personal targeting knobs, YOE gates, and rule source audit.',
        icon: SlidersHorizontal,
      },
      {
        id: 'blocklist',
        label: 'Blocklist',
        description: 'DB-backed blocked companies, built-in overrides, and consulting/staffing JD phrases.',
        icon: Ban,
      },
      {
        id: 'regex',
        label: 'Regex Rules (Adv)',
        description: 'Built-in and custom title/JD disqualifier regexes with live dry-run testing.',
        icon: Filter,
      },
    ],
  },
  {
    title: 'Integrations',
    items: [
      {
        id: 'quotas',
        label: 'Quotas & Gmail',
        description: 'Read-only Gmail alert ingestion, SerpApi / JSearch usage quotas, and Gemini verifier status.',
        icon: ShieldCheck,
      },
    ],
  },
];

const SECTION_META: Record<SettingsSection, RailItem> = RAIL_GROUPS.reduce(
  (acc, g) => {
    for (const item of g.items) acc[item.id] = item;
    return acc;
  },
  {} as Record<SettingsSection, RailItem>,
);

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
  const [sourcesSubTab, setSourcesSubTab] = useState<'search' | 'health'>('search');
  const activeMeta = SECTION_META[section];

  const handleCompaniesSubTabChange = (next: 'companies' | 'search' | 'health') => {
    if (next === 'companies') {
      onSectionChange('watchlist');
    } else {
      setSourcesSubTab(next);
      if (section !== 'sources') onSectionChange('sources');
    }
  };

  const handleConfigSubTabChange = (next: ConfigSubTab) => {
    onSectionChange(next);
  };

  const watchlistedCount = companies.filter((c) => c.is_watchlisted).length;

  return (
    <div className="rd-settings">
      <nav className="rd-settings-rail" aria-label="Settings sections">
        {RAIL_GROUPS.map((group) => (
          <div key={group.title} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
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
              const isActive = section === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`nav-item ${isActive ? 'active' : ''}`}
                  aria-current={isActive ? 'page' : undefined}
                  onClick={() => onSectionChange(item.id)}
                  style={{ width: '100%', justifyContent: 'flex-start', textAlign: 'left' }}
                >
                  <Icon size={15} />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 18, fontWeight: 700 }}>{activeMeta.label}</h2>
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
            <div className="tabs" role="tablist" aria-label="Sources & sync views" style={{ marginBottom: 0 }}>
              <button
                type="button"
                role="tab"
                aria-selected={sourcesSubTab === 'search'}
                className={`tab-btn ${sourcesSubTab === 'search' ? 'active' : ''}`}
                onClick={() => setSourcesSubTab('search')}
              >
                <Search size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                APIs &amp; On-Demand Sync
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sourcesSubTab === 'health'}
                className={`tab-btn ${sourcesSubTab === 'health' ? 'active' : ''}`}
                onClick={() => setSourcesSubTab('health')}
              >
                <Activity size={13} style={{ marginRight: 5, verticalAlign: -2 }} />
                Sync Health &amp; Cooldowns
              </button>
            </div>

            <CompaniesPage
              companies={companies}
              subTab={sourcesSubTab}
              onSubTabChange={handleCompaniesSubTabChange}
              hideHeaderTabs
              onRefresh={onRefresh}
              notify={notify}
            />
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

        {(section === 'rules' || section === 'blocklist' || section === 'regex' || section === 'quotas') && (
          <ConfigurationPage
            subTab={section}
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
