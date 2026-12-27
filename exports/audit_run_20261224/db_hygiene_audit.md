# DB Leak, Alias, Token-Collision & Watchlist Hygiene Audit

- **Audit Date:** 2026-12-24
- **Scope:** Read-only audit of `baseline_snapshot.json`, `backend/data/job_applier.db` (WAL, opened `mode=ro`), `backend/app/data/company_catalog_seed.json`, and `backend/app/services/{classifier,company_intel,scoring,enterprise_sync}.py`.
- **Zero mutations** made to `job_applier.db`, `company_catalog_seed.json`, or any source file.
- **Patch Artifact:** [`hygiene_patches.csv`](file:///C:/Users/Ashit/.gemini/antigravity/scratch/job-applier/exports/audit_run_20261224/hygiene_patches.csv) — **79 rows** (`session=audit_20261224_hygiene`): **27 `BLOCK_SERVICE`**, **14 `gcc` promotions**, **38 `established_product` promotions**. Verified `conflicts: 0` via `import_blr_corridor_csv.py --dry-run`.

## Executive Summary

| Metric | Count | Key Finding |
|---|---|---|
| Active jobs (`is_active=1`) | **564** | `gcc`: 309 · `established_product`: 127 · `early_or_unverified`: 128 · `service`: 0 |
| Unique companies in `active_jobs_grouped` | **261** | `gcc`: 83 · `established_product`: 70 · `early_or_unverified`: 108 |
| Net-new IT services / staffing / EOR / agency leaks | **27** | 26 in `early_or_unverified` (incl. `CLANX` 10 jobs, `Flexiple` 2, `Versatile Club EOR` 1, `Aivar Innovations` 1) + **1 in `gcc` (`YMinds Artificial Intelligence LLP`)** via `intel` substring bug |
| Verified GCC / Product promotions stuck in `early_or_unverified` | **52** | 14 `gcc` (incl. `JPMorgan Chase` **applied #597**, `Carelon`, `Dexcom`, `7-Eleven GSC`) + 38 `established_product` (incl. `Snabbit`, `Impact Analytics`, `Pismo`, `Q2ebanking`, `Loco`, `Level AI`, `Triomics`) |
| P0 Classifier Substring Bugs (`_contains_phrase`) | **2 live** | `intel` → `YMinds Artificial Intelligence LLP` (`gcc`), `scaler` → `Zscaler` / `Zscaler Inc` (mis-reasoned) + `galaxe` → `galaxeye` risk |
| Missing/broken alias & canonicalization gaps | **15+ pairs** | `classify_company()` skips `canonicalize_company_name()`, stranding `Hewlett Packard Enterprise`, `Jp Morgan And Chase`, `Disney Hotstar`, `First American` |
| `service_hint` tokens `len <= 5` | **51** | **0** active collisions via `_matches_company_token`; **1** substring-only risk (`galaxe` vs `galaxeye`) |
| Watchlist `daily` → `weekly` candidates | **89 / 146** | 84 `ok_zero_blr` + `emp>=2`, 3 `healthy` + `emp>=3` (`Swiggy`, `Grab`, `Commvault`), 2 `ok_zero_blr` + `emp<2` (`Couchbase`, `Aspora` w/ `fetched=0`) |
| Broken / degraded boards & portals | **1 active + 2 retired + 9 never-synced** | **Active 429:** `Microsoft` (`eightfold_pcsx`, 17/25 non-ok, in cooldown). **Recently recovered:** `NVIDIA` (6/22), `Qualcomm` (9/19), `Intuit`/`Optum` (12/19-20 `urlsplit` fixed). **Retired in code:** `Schneider Electric` (14 timeouts), `Booking.com` (8 DNS/timeout). **Watchlist `NO_SYNC_RUN`:** 9 (`6 new`, `3 healthy`) |
| Catalog / Seed cross-tier conflicts | **0** | 0 overlaps across `gcc`/`established_product`/`service_hint` in both DB & seed; minor DB-ahead-of-seed drift (5 `established_product`, 2 `service_hint`) |

---

## 1. Slipped IT Services / Consulting / ER&D / Staffing / EOR Leaks

### 1A. Critical Leak Inside `gcc` (Substring Bug)
- **Job #718 — `YMinds Artificial Intelligence LLP`** (`serpapi_gjobs`, `discovered`): Stored as `gcc` with reason **`Verified Bengaluru GCC / enterprise tech center (Intel).`** because `_contains_phrase('yminds artificial intelligence llp', 'intel')` uses raw substring match (`len('intel') == 5 > 4`) and hits `"intel"` inside `"intelligence"`. Even though `yminds.ai` was auto-learned into DB `service_hint` (not in seed), it doesn't match the LLP name. Fix: add `yminds` (`BLOCK_SERVICE` in `hygiene_patches.csv`) **AND** switch `classifier.py` lines 141 & 146 from `_contains_phrase` to `_matches_company_token`.

### 1B. Net-New Leaks Inside `early_or_unverified` (26 Companies → `BLOCK_SERVICE` in `hygiene_patches.csv`)

| Company | Active Jobs | Type | Canonical Key (`service_hint`) | Evidence / Risk Note |
|---|---:|---|---|---|
| `CLANX` | 10 (9 gmail, 1 serpapi) | Staffing / Recruiting Agency | `clanx` | Kocoa Technologies Pvt Ltd; **also triggers Indeed digest mis-attribution** (Amazon/ADCI, Cognite, GE Vernova, Quest Global, Smallest.ai attributed to CLANX!) |
| `Flexiple` | 2 (#875, #877) | Staffing / Micro-GCC Builder | `flexiple` | Curated talent network, offshore team building & managed payroll |
| `Versatile Club Employer of Record` | 1 (#876) | Employer of Record (EOR) | `versatile club` | Service-fee EOR ($149/emp/mo) hiring on behalf of foreign startups |
| `Customertimes` | 1 (#1058) | IT Services / Salesforce SI | `customertimes` | Global digital engineering & Salesforce/SAP/Dynamics consulting |
| `Fluxon` | 1 (#779) | Product Consultancy / Staff Aug | `fluxon` | Dedicated/embedded engineering studio serving external clients |
| `Saarthee` | 1 (#521) | Analytics / AI Consulting | `saarthee` | Data/analytics/AI consulting firm at Embassy TechVillage |
| `Recrosoft` | 1 (#1027) | Staffing / IT Services | `recrosoft` | Recro developer-first talent/staffing platform |
| `Rempact` | 1 (#695) | Recruitment-led EOR | `rempact` | Hiring on behalf of US startups; #695 `'Backened - Triomics'` is actually **Triomics** (added separately to `established_product`) |
| `TalentConnect` | 1 (#981) | Staffing / Recruiting | `talentconnect` | Recruitment agency / talent sourcing network |
| `Tech Bluwork` | 2 (#610, #626) | IT Services / Consulting | `tech bluwork` | Tech Bluwork Pvt Ltd — IT services & consulting |
| `NeoGenCode Technologies Pvt Ltd` | 2 (#648, #1043) | IT Services / Custom Dev | `neogencode` | NeoGenCode Technologies Pvt Ltd — custom software dev & AI services |
| `Rarr Technologies` | 2 (#599, #763) | IT Services / IT Staffing | `rarr technologies` | Custom ERP/dev + dedicated IT staffing arm (full name avoids short-token FP) |
| `dooscale` | 1 (#661) | B2B / Odoo Agency | `dooscale` | WiDD Digital Labs — B2B marketing & Odoo web agency |
| `Fiddle Leaf Solutions` | 1 (#1049) | IT Services / Staffing | `fiddle leaf solutions` | Custom software consulting & technical staffing |
| `Data Wave Technologies` | 1 (#690) | IT Services / Temp Staffing | `data wave technologies` | Full-name key preserves `DataWeave` (product) untouched |
| `Proglobal Software` | 1 (#795) | IT Services / Custom Dev | `proglobal software` | Custom web/mobile/ERP dev shop (Mathikere, Bengaluru) |
| `Digitrix Software` | 1 (#660) | IT Services / Custom Dev | `digitrix software` | Custom software/IoT/AI services (HQ Vadodara) |
| `Crewlia` | 1 (#1053) | Staffing / Talent Ops | `crewlia` | Global staffing & AI-driven ops platform |
| `Duruper` | 1 (#816) | Recruitment / Staffing | `duruper` | Tech recruitment partner matching engineers to global clients |
| `Shuru` | 1 (#838) | AI Engineering Services | `shuru` | Shuru Technologies — AI-native engineering services & consulting |
| `Shimento` | 1 (#791) | IT / AI Services | `shimento` | ShimentoX — AI & digital solutions delivery firm (Brookefield) |
| `XcelPros` | 1 (#978) | Dynamics 365 Consulting | `xcelpros` | Hybrid consulting + niche add-ons; JD explicitly states 'Technology Consulting' |
| `FyerX Global Private Limited` | 1 (#658) | Digital / IT Services | `fyerx` | FyerX Global Pvt Ltd — marketing execution & SAP/full-stack services |
| `Aivar Innovations` | 1 (#90) | AI Services (AWS Partner) | `aivar innovations` | Live JD explicitly says: *'AI-native services company and AWS Preferred Partner'*. **Orphaned in `catalog.profile`!** |
| `Appexert Labs` | 1 (#879) | Remote Dev / Hiring Platform | `appexert labs` | AI-powered remote engineering teams & automated hiring infra |
| `Larsen & Toubro` | 1 (#734) | Conglomerate / IT-ER&D Services | `larsen & toubro` | Naukri `'WFH only'`; L&T Infotech/Minds/Technology already blocked in `service_hint` |
| `YMinds Artificial Intelligence LLP` | 1 (#718) | AI/IT Services (LLM/LLP) | `yminds` | Was mis-classified as **`gcc`** via `intel` substring collision! Covers `YMinds Artificial Intelligence LLP` |

### 1C. Borderline / Review / Mis-Attributed (NOT auto-blocked in CSV)
- **Mis-attributed aggregator rows (do NOT block the wrong company name!):**
  - `#800 'AI Labs'` (`gmail_alert`): JD body actually says **`IDFC FIRST Bank`** — LinkedIn alert digest parser bug.
  - `#810 'Arcana'` (`serpapi_gjobs`): URL is `drjobpro.com/...-crewmeister-...` — aggregator mismatch. Also `arcana` is in `catalog.profile`.
  - `#717 'Hitachi Global'` (`serpapi_gjobs`): URL is `instahyre.com/...-oneshot-ai-bangalore`! Note: actual Hitachi Digital Services / GlobalLogic IS IT/digital engineering services (`global logic` already blocked); do NOT promote `hitachi` to `gcc`.
  - `#736 'Regency Technologies'` (`gmail_alert`): Naukri digest JD actually ends with **`Iron Mountain`** (enterprise GCC!).
  - `#413 'YourMoneyWise'` (`serpapi_gjobs`): URL `joinsaarthi.com/jobs/lyric/...`, JD literally says **`CRED's credit card payment platform`**.
  - `#686 '7-Eleven Global Solution Center – India'` (`gmail_alert`): alert resolver matched `jobs.smartrecruiters.com/PentozTechnology/...` (wrong target URL!).
  - `#750 'Cambium Networks'` (`serpapi_gjobs`): sourced via `jobs.tryclub.com/projects/...` (freelance/project board).
  - `#1057 'CLANX'` (`serpapi_gjobs`): URL points to `jobs.ashbyhq.com/smallest/...` (`Smallest.ai` / `M`).
  - `#818–#829 'CLANX'` (`gmail_alert`, 9 rows): Indeed alert email subject `'Senior Backend Engineer - Bengaluru at CLANX'` poisoned parser attribution for `Cognite`, `GE Vernova`, `ADCI - Karnataka` (Amazon), and `Quest Global` (blocked IT services!).
  - `#411 'TechnoIogy@IA'` (`serpapi_gjobs`): Capital-`I` typo on LinkedIn; JD is **`Impact Analytics`** (Series D retail AI SaaS).
  - `#603 'ECL'` (`gmail_alert`): JD is **`Efficient Capital Labs`** ($21.5M Series A fintech).
  - `#695 'Rempact'` (`serpapi_gjobs`): JD title `'Backened - Triomics'` — actual company is **`Triomics`** (oncology EHR AI).
- **Borderline hybrid/studio firms (human review recommended):**
  - `Eclatron Technologies` (#755): industrial IIoT/OPC UA engineering firm (ER&D services vs product).
  - `The Alter Office` (#649): Bengaluru product studio / design agency building backend for an AdTech platform.
  - `The AI Matters` (#770): `theaimatters.com/jobs/job_details.php` looks like a contract job aggregator, not direct employer.
  - `Rani` (#414): 6-month contract video engineering role on `productbased.in` with unknown employer.
  - **In `catalog.established_product` / `catalog.gcc` — checked & flagged for awareness:**
    - `axtria` (`established_product`, `healthcare=yes`): Life Sciences **hybrid SaaS + consulting** (DataMAx/SalesIQ + heavy pharma analytics consulting — monitor if consulting roles pollute feed).
    - `bmw techworks` (`gcc`): JV between BMW Group & **Tata Technologies** (mostly captive BMW software, but Tata Tech JV — keep or monitor).
    - `sears holdings` (`gcc`): Legacy retail captive IT (low tier/relevance; `TRACK_CATALOG_LOW_PRIORITY`).
    - `bridgeline digital` (`established_product`): HawkSearch SaaS + digital agency services legacy.
    - `datatex`, `crimsonlogic`, `digital harbor`, `fiorano`, `tecnotree`, `energy exemplar`, `channel factory`, `konovo`, `glomopay`: verified as **product/SaaS** companies (keep).
- **Unverified / insufficient signal in `early_or_unverified` (left untouched):** `Archer`, `Bert Labs`, `Brigade Group` (real estate conglomerate), `Dabba Network`, `Kake`, `Lane`, `Meridian Review Group`, `Oribah Inc.`, `PlotPix` (seed AI video, already in `catalog.profile`), `Ryvo`, `Satori`, `Tap Growth ai`, `Transactor`.

---

## 2. Real GCC & Established Product Companies Stuck in `early_or_unverified`

All **14 GCC** and **38 Established Product** promotions are staged in [`hygiene_patches.csv`](file:///C:/Users/Ashit/.gemini/antigravity/scratch/job-applier/exports/audit_run_20261224/hygiene_patches.csv) with `comp_tier_est`, `healthcare_badge`, and `stack_signals`.

### 2A. GCC Promotions (14)

| Company | Canonical Key | `comp_tier_est` | Healthcare | Active Jobs / Why Stuck |
|---|---|---|---|---|
| Carelon Global Solutions India | `carelon` | `strong_tier2_25_42` | `yes` | Elevance Health healthcare GCC (formerly Legato). Stuck in early_or_unverified (#1021). |
| 7-Eleven Global Solution Center – India | `7-eleven` | `strong_tier2_25_42` | `no` | 7-Eleven global retail tech GSC (7NOW/7Rewards/POS). Stuck in early_or_unverified (#614/#686; note #686 URL wrongly resolved to PentozTechnology). |
| Collins Aerospace | `collins aerospace` | `mid_18_30` | `no` | RTX Corp aerospace engineering GCC. Stuck in early_or_unverified (#679). |
| Dexcom | `dexcom` | `strong_tier2_25_42` | `yes` | Already in catalog.healthcare but missing from catalog.gcc! MedTech CGM GCC (#605). |
| Gilbarco Veeder-Root | `gilbarco veeder root` | `mid_18_30` | `no` | Vontier/Fortive fueling & retail automation GCC. Stuck in early_or_unverified (#519). |
| Esko | `esko` | `mid_18_30` | `no` | Veralto subsidiary; Bengaluru is primary global R&D hub. Stuck in early_or_unverified (#672). |
| BT Group | `bt group` | `mid_18_30` | `no` | UK telecom giant digital/tech GCC. Stuck in early_or_unverified (#584/#817/#473; also case duplicate 'Bt Group'). |
| Aon | `aon` | `mid_18_30` | `no` | Global risk & health solutions GCC in Bengaluru. Stuck in early_or_unverified (#464). |
| Rocket India | `rocket india` | `strong_tier2_25_42` | `no` | Rocket Companies (Rocket Mortgage) Bengaluru GCC. Using 'rocket india' to avoid matching unrelated 'Rocket' startups (#459). |
| Disney (India) Private Limited | `disney` | `strong_tier2_25_42` | `no` | Disney India tech (#1045). Also add alias 'disney hotstar -> jiostar' to unify #881. |
| Jones Lang LaSalle (JLL) | `jones lang lasalle` | `mid_18_30` | `no` | JLL Bengaluru tech/data GCC. Job #878 had Naukri typo 'Pv T'. |
| First American | `first american` | `mid_18_30` | `no` | Parent key missing — only 'first american india' exists in catalog.gcc! Fixes #1023 (better yet: also alias 'first american -> first american india'). |
| JPMorgan Chase | `jpmorgan chase` | `tier1_35_plus` | `no` | RESOLVES ORPHAN ALIAS TARGET: 6 aliases map to 'jpmorgan chase', yet only 'jpmorgan' is in catalog.gcc. Fixes APPLIED job #597 ('Jp Morgan And Chase')! |
| Nielsen Sports | `nielsen sports` | `mid_18_30` | `no` | Nielsen analytics GCC unit. Stuck in early_or_unverified (#608). |

### 2B. Established Product Promotions (38)

| Company | Canonical Key | `comp_tier_est` | Healthcare | Active Jobs / Why Stuck |
|---|---|---|---|---|
| Q2ebanking (Q2 Software) | `q2ebanking` | `strong_tier2_25_42` | `no` | Public US digital banking SaaS (Q2 Holdings) BLR engineering center (#1047/#1052). |
| Pismo | `pismo` | `strong_tier2_25_42` | `no` | Visa-acquired cloud-native core banking/issuer-processing platform (#1028). |
| Alegeus | `alegeus` | `mid_18_30` | `yes` | Healthcare consumerism & HSA/FSA SaaS platform (#773). |
| Streamline Healthcare Solutions | `streamline healthcare` | `mid_18_30` | `yes` | Behavioral health EHR product company (#1048). |
| EMTensor GmbH | `emtensor` | `mid_18_30` | `yes` | Medical imaging hardware/software company (#646). |
| Syndigo | `syndigo` | `mid_18_30` | `no` | Global product experience & MDM SaaS (#813). |
| Tala | `tala` | `strong_tier2_25_42` | `no` | Series E global consumer fintech (#488). |
| Locus | `locus` | `strong_tier2_25_42` | `no` | Series C agentic transportation management SaaS (#494/#748 'Locus group.'). |
| Snapmint | `snapmint` | `mid_18_30` | `no` | Established Indian BNPL/zero-cost EMI fintech (#613/#780). |
| Ditto Insurance | `ditto insurance` | `mid_18_30` | `no` | Zerodha/Rainmatter-backed insurtech (Finshots sibling) (#811). |
| GoodScore | `goodscore` | `mid_18_30` | `no` | $13M Series A led by Peak XV Partners (#593). |
| Loco | `loco` | `mid_18_30` | `no` | $42M Series A (Hashed/Krafton). Already in catalog.profile (#316)! |
| Snabbit | `snabbit` | `strong_tier2_25_42` | `no` | $56M+ funded quick-service consumer startup ($350M+ valuation). Already in catalog.profile (#182)! |
| Impact Analytics | `impact analytics` | `strong_tier2_25_42` | `no` | $40M Series D growth SaaS (Sageview/Vistara). Already in catalog.profile (#469; also linked to #411 'TechnoIogy@IA')! |
| Conviva | `conviva` | `strong_tier2_25_42` | `no` | Global streaming & AI experience analytics SaaS (#575). |
| BrightEdge | `brightedge` | `mid_18_30` | `no` | Enterprise SEO/content performance SaaS (#1054). |
| Eltropy | `eltropy` | `mid_18_30` | `no` | Digital communications & Agentic AI SaaS for credit unions (#776). |
| Azuga, Inc | `azuga` | `mid_18_30` | `no` | Bridgestone-backed fleet telematics SaaS (#831). |
| Level AI | `levelai` | `strong_tier2_25_42` | `no` | Series C AI-native enterprise contact center SaaS (#412). Also add alias 'level ai -> levelai'. |
| Wealthy (wealthy.in) | `wealthy` | `mid_18_30` | `no` | Bengaluru-HQ BuildWealth fintech platform (#664). |
| ShopDeck | `shopdeck` | `mid_18_30` | `no` | $8M funded (Bessemer/Elevation) D2C enablement SaaS (#662). |
| Efficient Capital Labs (ECL) | `efficient capital labs` | `mid_18_30` | `no` | $21.5M Series A fintech. Add alias 'ecl -> efficient capital labs' to fix #603! |
| Commenda | `commenda` | `mid_18_30` | `no` | $9.9M funded AI-native compliance SaaS (#738). |
| OneFin | `onefin` | `mid_18_30` | `no` | YC W17 lending management/origination SaaS (#872). |
| Trendlyne | `trendlyne` | `mid_18_30` | `no` | IIFL-backed profitable financial markets product. Already in catalog.profile (#123)! |
| StackBOX | `stackbox` | `mid_18_30` | `no` | $4M Series A logistics/WMS SaaS. Already in catalog.profile (#647)! |
| Synapsewave Innovations | `synapsewave` | `mid_18_30` | `no` | Post-trade/brokerage software products. Already in catalog.profile (#79/#568)! |
| Belong | `belong` | `mid_18_30` | `no` | $5M Elevation-backed NRI fintech (GIFT City). Already in catalog.profile (#319)! |
| Klubworks (Klub) | `klubworks` | `mid_18_30` | `no` | Bengaluru-HQ revenue-based financing platform (#566). |
| Klimb.io | `klimb.io` | `mid_18_30` | `no` | B2B ATS & recruitment automation SaaS product (#786). |
| GreedyGame (PubScale) | `greedygame` | `mid_18_30` | `no` | Revenue-generating adtech/monetization product company (#594). |
| DataFlow Group | `dataflow` | `mid_18_30` | `no` | Global primary source verification & licensing platform (#467). |
| Firstprinciple Appsforbharat | `firstprinciple appsforbharat` | `mid_18_30` | `no` | RESOLVES ORPHAN ALIAS TARGET: 'appsforbharat' aliases here, yet missing from catalog.established_product! Sri Mandir Series C (#465). |
| OLake (Datazip) | `olake` | `mid_18_30` | `no` | Open-source Iceberg replication tool built by funded Datazip (#663). |
| Enterprise Bot | `enterprise bot` | `mid_18_30` | `no` | $2.25M funded enterprise AI assistant SaaS (#604). |
| LetsTransport | `letstransport` | `mid_18_30` | `no` | Funded intra-city logistics platform (#787; note Cutshort URL slug had '-Freelancer-'). |
| Trellint | `trellint` | `mid_18_30` | `no` | Modaxo (Constellation Software) vertical transit/curbside software company (#1026). |
| Triomics | `triomics` | `mid_18_30` | `yes` | Agentic AI platform for oncology EHRs; surfaced via Rempact EOR job #695 ('Backened - Triomics'). |

> **Note on `clear` (`ClearTax`):** Deliberately **excluded** from `hygiene_patches.csv` even though `cleartax` aliases to `clear`, because `classifier.py` currently uses substring matching (`_contains_phrase`) for `len >= 5`, so adding `clear` would falsely match `Clearwater Analytics` (or any `'Clear...'` firm). Add `clear` **after** switching `classifier.py` lines 141 & 146 to `_matches_company_token`.

> **Already in `catalog.gcc` but stuck due to missing alias/canonicalization in `classify_company()`:** `Hewlett Packard Enterprise` (#696, #1025 → `hpe`), `Disney Hotstar` (#881 → `jiostar`). Adding canonicalization fixes them without duplicating catalog entries.

---

## 3. Missing `CompanyAlias` Pairs & Canonicalization Root-Cause Bug

### 3A. Root-Cause Bug in `classifier.py`
`classify_company()` (`backend/app/services/classifier.py:109-157`) **never calls `canonicalize_company_name()`**, so existing DB `CompanyAlias` rows are completely ignored during tier classification! That is why:
- `Hewlett Packard Enterprise` (`#696`, `#1025`) stayed `early_or_unverified` despite alias `'hewlett packard enterprise' -> 'hpe'` and `'hpe'` being in `catalog.gcc`.
- `Jp Morgan And Chase` (`#597`, **`status=applied`** — duplicate of `#772` `JPMorgan Chase`!) stayed `early_or_unverified` despite alias `'jp morgan and chase' -> 'jpmorgan chase'`.
- `Disney Hotstar` (`#881`) stayed `early_or_unverified` despite `'hotstar' -> 'jiostar'`.

### 3B. Recommended New `CompanyAlias` Pairs (DB + `company_catalog_seed.json`)

| Alias (lowercase) | Canonical Target | Source / Rationale |
|---|---|---|
| `disney hotstar` | `jiostar` | Job #881 JD literally reads `JioHotstar`; `hotstar -> jiostar` exists |
| `disney (india) private limited` | `disney` | Job #1045 legal India entity name |
| `first american` | `first american india` | Job #1023 parent name vs `first american india` in `catalog.gcc` |
| `ecl` | `efficient capital labs` | Job #603 LinkedIn abbreviation |
| `technoiogy@ia` | `impact analytics` | Job #411 LinkedIn capital-`I` typo; JD is Impact Analytics |
| `level ai` | `levelai` | Standard spaced form of `levelai` (job #412) |
| `locus group` | `locus` | Job #748 `'Locus group.'` vs #494 `'Locus'` |
| `bosch group` | `bosch` | Active job # (`Bosch Group`) vs watchlist `Bosch` (canonicalizes today, explicit alias safer) |
| `eclinical solutions` | `eclinical` | Watchlist id=166 vs `catalog.established_product` `eclinical` |
| `h&m group` | `h&m` | Watchlist id=176 vs `catalog.gcc` `h&m` |
| `sixt r&d` | `sixt` | Watchlist id=163 vs `catalog.gcc` `sixt` |
| `becton dickinson (bd)` | `becton dickinson` | Watchlist id=177 vs `catalog.gcc` `becton dickinson` |
| `continental (contitech)` | `continental` | Watchlist id=181 vs `catalog.gcc` `continental` |
| `dolby laboratories` | `dolby` | Enterprise portal `Dolby Laboratories` vs `catalog.gcc` `dolby` |
| `siemens digital industries software` | `siemens` | Active GCC job vs `catalog.gcc` `siemens` |
| `societe generale global solution centre` | `societe generale` | Active GCC job vs `catalog.gcc` `societe generale` |
| `bt group` | `bt group` | Normalize case duplicate (`BT Group` vs `Bt Group`, jobs #584/#817 vs #473) |
| `jll` | `jones lang lasalle` | Common abbreviation; fixes Naukri legal name `Jones Lang Lasalle Property Consultants India Pv T` |
| `jones lang lasalle property consultants india pv t` | `jones lang lasalle` | Truncated/typo'd Naukri entity name (job #878) |
| `carelon global solutions india` | `carelon` | Elevance Health India legal entity (job #1021) |
| `7-eleven global solution center` | `7-eleven` | India GSC legal entity (jobs #614, #686) |
| `primetrace technologies` | `primetrace` | Active jobs #618 & #699 split across two names |
| `versatile club employer of record` | `versatile club` | Job #876 EOR suffix |
| `shimento india` | `shimento` | Naukri snippet uses `Shimento India` (job #791) |
| `data wave technologies india` | `data wave technologies` | Naukri URL uses `data-wave-technologies-india` (job #690) |
| `bolna ai` | `bolna` | Watchlist id=169 vs `catalog.established_product` `bolna` |
| `sap careers` | `sap` | Active `serpapi_gjobs` noise (3 jobs labeled `'SAP Careers'`) |
| `dexcom inc` | `dexcom` | Naukri snippet uses `Dexcom Inc` (job #605) |

### 3C. Existing Alias Integrity Anomalies
- **3 orphan canonical targets** (target not present in `gcc` / `established_product` / `service_hint`):
  - `jpmorgan chase` (targeted by 6 aliases!) → **fixed in `hygiene_patches.csv`**
  - `firstprinciple appsforbharat` (targeted by `appsforbharat`) → **fixed in `hygiene_patches.csv`**
  - `clear` (targeted by `cleartax`) → **hold until `_matches_company_token` fix** (avoid `Clearwater` substring collision)
- **7 alias keys also present in catalog tiers:** `amex` (`gcc`), `booking` (`established_product`), `citi` (`gcc`), `curefit` (`established_product`), `fidelity` (`gcc`), `jpmorgan` (`gcc`), **`prime video` (`established_product`, while target `amazon` is `gcc` — cross-tier mismatch!)**.
- **Chained aliases:** `0`.

---

## 4. Overly Broad `service_hint` Tokens (`len <= 5`) & Substring Collisions

- **Total `service_hint` tokens `len <= 5`:** **51**
  - `len == 2` (1): `ey`
  - `len == 3` (17): `bcg`, `bdo`, `cgi`, `dxc`, `exl`, `hcl`, `hgs`, `htc`, `lti`, `ltm`, `pwc`, `rsm`, `tcs`, `ust`, `vml`, `wns`, `wpp`
  - `len == 4` (11): `atos`, `bain`, `bodh`, `epam`, `gavs`, `hays`, `kpit`, `kpmg`, `ltts`, `ttec`, `vvdn`
  - `len == 5` (22): `absyz`, `aegis`, `alten`, `antal`, `capco`, `devon`, `emids`, `eteam`, `grats`, `havas`, `iopex`, `modis`, `nityo`, `quess`, `ridik`, `subex`, `tieto`, `univi`, `vdart`, `vlink`, `vrize`, `wipro`
- **Collision check via `_matches_company_token` (runtime `service_hint` matcher):**
  - vs `catalog.gcc` (218), `catalog.established_product` (421), `catalog.healthcare` (77), `watchlist` (184), `active_jobs` (261), `aliases` (117): **0 collisions** (and **0** for `profile_blocked`).
  - Higher-watch short tokens if future firms are ingested: `devon` (DevOn IT vs Devon Energy), `htc` (HTC Global Services vs HTC Corp), `modis` (Modis staffing — word-safe, watch Modi-prefixed brands), `bodh`, `grats`, `univi`, `aegis` (Aegis BPO vs Aegis AI startups). Keep full legal names for any future additions (`len <= 4` auto-learn guard is already good).
- **Collision check via `_contains_phrase` (substring trap!):**
  - `service_hint` vs catalog (if `_contains_phrase` were ever used): **1 risk** — `galaxe` (6 chars) substring-matches **`galaxeye`** (`established_product`, space-tech startup!).
  - **Active live bug in `classifier.py` lines 141 & 146** (where `_contains_phrase` IS actually used for `gcc` & `established_product`!):
    - `intel` (`gcc`, len 5) → falsely matched **`YMinds Artificial Intelligence LLP`** (1 active job #718).
    - `scaler` (`established_product`, len 6) → falsely reasoned **`Zscaler`** (4 active jobs) and **`Zscaler Inc`** (1 active job #) as `(Scaler)`.
    - **Fix:** Replace `_contains_phrase(comp_low, gcc)` / `_contains_phrase(comp_low, prod)` with `_matches_company_token(comp_low, ...)` in `backend/app/services/classifier.py`.
- **Note on `rawingestionevent` `blocked_company` sample:** `Ingersoll Rand Compressor Systems & Services` (1 `jsearch` event, 2026-12-23) returned `filter_reason='blocked_company'`, though neither `service_hint` nor `profile_blocked` matches it now (likely matched a JD signal or transient rule — worth confirming Ingersoll Rand isn't blocked if wanted). All other sampled blocks (`dentsu`, `UST`, `Accelon Consulting`, `PradeepIT`, `Quest Global`, `Tieto`, `Capgemini`, `Michael Page`, `Kyndryl`, `Happiest Minds`, `PwC India`, `Cyient`, `Fractal Analytics`, `Genpact`, `Integrated Personnel Services`, `Luxoft`, `YASH Technologies`) are valid IT services/staffing blocks.

---

## 5. Watchlist Cadence & Broken Board / Enterprise Portal Audit

### 5A. Summary
- **Watchlist `company` table:** 184 companies (`daily`: **146**, `weekly`: **38**).
- **Watchlist `board_health`:** `ok_zero_blr`: **124**, `healthy`: **54**, `new`: **6**. (`slug_404`: 0, `timeout_error`: 0, `blocked_403`: 0, `rate_limited_429`: 0, `error`: 0 on `company` rows directly!)
- **Watchlist `ats_type`:** `greenhouse`: 104, `ashby`: 41, `smartrecruiters`: 17, `lever`: 12, `workday`: 6, `custom`: 3, `workable`: 1.
- **All-time `SyncRun` table (2,281 rows):** `ok`: 2,137 · `error`: 84 · `partial`: 28 · `rate_limited`: 19 · `cooldown`: 13.

### 5B. Broken / Rate-Limited / Degraded Enterprise Portals & Never-Synced Boards

| Entity / Channel | Type | Current State | Exact Error / Count | Recommendation |
|---|---|---|---|---|
| **Microsoft** (`apply.careers.microsoft.com`) | `eightfold_pcsx` | **ACTIVE `rate_limited_429`** (in `domaincooldown` until `2026-12-24 05:13 UTC`) | 10 `rate_limited` + 7 `cooldown` / 25 runs (`HTTP 429`) | **Repair/pace:** lower page cap/increase delay/move to `weekly` or rely on `serpapi_workday` X-Ray fallback |
| **NVIDIA** (`nvidia.eightfold.ai`) | `eightfold_pcsx` | Recovered (`ok`, `f=100`, `2026-12-23 23:14`) | 4 `rate_limited` + 2 `cooldown` / 22 runs (`HTTP 429`) | **Pace:** slow Eightfold pagination (`total_available=137`, truncated at 100) |
| **Qualcomm** (`careers.qualcomm.com`) | `eightfold_pcsx` | Recovered (`ok`, `f=100`, `2026-12-23 23:14`) | 5 `rate_limited` + 4 `cooldown` / 19 runs (`HTTP 429`) | **Pace:** slow Eightfold pagination (`total_available=337`, truncated at 100) |
| **Schneider Electric** (`careers.se.com`) | `jibe_official` | **Retired in code** (`enterprise_sync.py:1186`) | 14 `error` runs (`timeout_error: The read operation timed out`, ~49–65s each) | Already retired; track via Workday/JSearch if desired |
| **Booking.com** | `jibe_official` | **Retired in code** (`enterprise_sync.py:1186`) | 8 `error` runs (`getaddrinfo failed` / timeout through `2026-12-22`) | Already retired; keep Gmail Alerts/JSearch coverage |
| **Intuit** (`jobs.intuit.com`) | `sitemap_jsonld` | Recovered (`ok`, `f=1`, `2026-12-23 23:13`) | 12 historical `error` (`name 'urlsplit' is not defined` fixed after `2026-12-22`) | Keep; monitor low yield (`f=1`) |
| **Optum** (`careers.unitedhealthgroup.com`) | `sitemap_jsonld` | Recovered (`ok`, `f=10`, `2026-12-23 23:14`) | 12 historical `error` (`name 'urlsplit' is not defined` fixed after `2026-12-22`) | Keep; healthy |
| **JPMorgan Chase** (`jpmc.fa.oraclecloud.com`) | `oracle_cloud` | Recovered (`ok`, `f=93`, `2026-12-23 23:14`) | 3 historical `error` (`HTTP 302` through `2026-12-18`) | Keep; healthy |
| **Rippling** (`api.rippling.com`) | `rippling_ats` | Recovered (`ok`, `f=739`, `2026-12-23 23:13`) | 1 historical `error` (`RawJobPosting` validation on `2026-12-15`) | Keep; healthy |
| **Atlassian** / **Roche** | `atlassian_careers` / `phenom_official` | `ok` (`f=0`, `2026-12-23 23:13`) | 0 errors, 0 jobs returned | Check if BLR API query changed / move to `weekly` |
| **Transient DNS outage (`2026-12-17 05:00`)** | Multiple | Recovered | `[Errno 11001] getaddrinfo failed` hit `Instawork`, `Grab`, `Temporal`, `Pocket FM`, `ABB`, `Oracle`, `Honeywell`, `Nokia`, `gmail_alert`, `jsearch`, `serpapi_*` | No board repair needed (local DNS hiccup) |
| **9 Watchlist `NO_SYNC_RUN` rows** | `workday` (6) / `custom` (3) | `6 new`, `3 healthy` (`http=None`) | `Sprinklr` (107), `Zepto` (108), `Juspay` (109), `Genesys` (110), `Zebra` (111), `Solventum` (116), `Takeda` (117), `AstraZeneca` (118), `Optum` (119) | Expected (tracked via disabled Workday X-Ray / `sitemap_jsonld` / manual); verify `Zepto`/`Juspay` keep custom status clear |
| **Aspora** (`id=172`, `ashby:Aspora`) | `ashby` | `ok_zero_blr` (**`fetched=0`**, `emp=0`, 3 runs) | 0 total postings returned (possible slug casing or empty board) | **Verify slug** (`aspora` vs `Aspora`) & move to `weekly` |

### 5C. `daily` → `weekly` Cadence Recommendations (**89** of 146 `daily` boards)

Includes **84** `ok_zero_blr` (`emp >= 2`), **3** `healthy` (`emp >= 3`: `Swiggy`, `Grab`, `Commvault`), and **2** `ok_zero_blr` (`emp < 2`: `Couchbase` `emp=0`, `Aspora` `fetched=0, emp=0`). Moving these 89 boards to `weekly` cuts daily ATS polling volume by **61%** (146 → 57 daily boards).

| ID | Company | ATS:Slug | Health | Latest `fetched` | `ever` | `emp` | Runs |
|---:|---|---|---|---:|---:|---:|---:|
| 12 | Swiggy | `smartrecruiters:Swiggy` | `healthy` | 133 | 0 | 25 | 11 |
| 64 | Grab | `smartrecruiters:Grab` | `healthy` | 417 | 1 | 16 | 16 |
| 56 | Commvault | `greenhouse:commvault` | `healthy` | 52 | 0 | 3 | 12 |
| 1 | Stripe | `greenhouse:stripe` | `ok_zero_blr` | 726 | 0 | 28 | 14 |
| 6 | Plane | `ashby:plane` | `ok_zero_blr` | 37 | 0 | 28 | 12 |
| 4 | Harness | `greenhouse:harnessinc` | `ok_zero_blr` | 58 | 1 | 27 | 19 |
| 11 | Zeta | `lever:zeta` | `ok_zero_blr` | 30 | 0 | 25 | 11 |
| 13 | Freshworks | `smartrecruiters:Freshworks` | `ok_zero_blr` | 116 | 0 | 25 | 11 |
| 15 | Databricks | `greenhouse:databricks` | `ok_zero_blr` | 724 | 0 | 25 | 12 |
| 17 | Samsara | `greenhouse:samsara` | `ok_zero_blr` | 308 | 0 | 25 | 12 |
| 21 | Zenoti | `greenhouse:zenoti` | `ok_zero_blr` | 55 | 0 | 25 | 11 |
| 22 | Yugabyte | `greenhouse:yugabyte` | `ok_zero_blr` | 21 | 0 | 25 | 11 |
| 23 | HighRadius | `greenhouse:highradius` | `ok_zero_blr` | 61 | 0 | 25 | 11 |
| 24 | InMobi | `greenhouse:inmobi` | `ok_zero_blr` | 54 | 0 | 25 | 13 |
| 28 | n8n | `ashby:n8n` | `ok_zero_blr` | 76 | 0 | 25 | 11 |
| 31 | Coupang | `greenhouse:coupang` | `ok_zero_blr` | 659 | 0 | 25 | 12 |
| 32 | Twilio | `greenhouse:twilio` | `ok_zero_blr` | 110 | 0 | 25 | 11 |
| 34 | MongoDB | `greenhouse:mongodb` | `ok_zero_blr` | 445 | 0 | 25 | 11 |
| 35 | Netskope | `greenhouse:netskope` | `ok_zero_blr` | 132 | 0 | 25 | 11 |
| 36 | Groww | `greenhouse:groww` | `ok_zero_blr` | 8 | 0 | 25 | 11 |
| 38 | Datadog | `greenhouse:datadog` | `ok_zero_blr` | 379 | 0 | 25 | 11 |
| 39 | Elastic | `greenhouse:elastic` | `ok_zero_blr` | 315 | 0 | 25 | 11 |
| 40 | New Relic | `greenhouse:newrelic` | `ok_zero_blr` | 39 | 0 | 25 | 11 |
| 41 | Figma | `greenhouse:figma` | `ok_zero_blr` | 152 | 0 | 25 | 11 |
| 43 | Sumo Logic | `greenhouse:sumologic` | `ok_zero_blr` | 27 | 0 | 25 | 11 |
| 44 | PubMatic | `greenhouse:pubmatic` | `ok_zero_blr` | 84 | 0 | 25 | 11 |
| 46 | Paytm | `lever:paytm` | `ok_zero_blr` | 186 | 0 | 25 | 11 |
| 47 | CRED | `lever:cred` | `ok_zero_blr` | 15 | 0 | 25 | 11 |
| 48 | Mindtickle | `lever:mindtickle` | `ok_zero_blr` | 18 | 0 | 25 | 11 |
| 54 | Truecaller | `greenhouse:truecaller` | `ok_zero_blr` | 39 | 0 | 25 | 11 |
| 55 | Glance | `greenhouse:glance` | `ok_zero_blr` | 24 | 0 | 25 | 11 |
| 58 | Mixpanel | `greenhouse:mixpanel` | `ok_zero_blr` | 43 | 0 | 25 | 11 |
| 60 | Wiz | `greenhouse:wizinc` | `ok_zero_blr` | 80 | 0 | 25 | 11 |
| 61 | Coupa | `lever:coupa` | `ok_zero_blr` | 41 | 0 | 25 | 16 |
| 67 | Payoneer | `greenhouse:payoneer` | `ok_zero_blr` | 100 | 0 | 25 | 11 |
| 70 | ZoomInfo | `greenhouse:zoominfo` | `ok_zero_blr` | 78 | 0 | 25 | 11 |
| 71 | BlackDuck | `greenhouse:blackduck` | `ok_zero_blr` | 48 | 0 | 25 | 11 |
| 74 | Neo4j | `greenhouse:neo4j` | `ok_zero_blr` | 55 | 0 | 25 | 11 |
| 75 | Recorded Future | `greenhouse:recordedfuture` | `ok_zero_blr` | 70 | 0 | 25 | 11 |
| 78 | Nium | `lever:nium` | `ok_zero_blr` | 39 | 0 | 25 | 11 |
| 79 | Five9 | `greenhouse:five9` | `ok_zero_blr` | 96 | 0 | 25 | 11 |
| 80 | ClickHouse | `ashby:clickhouse` | `ok_zero_blr` | 229 | 0 | 25 | 11 |
| 85 | OneTrust | `greenhouse:onetrust` | `ok_zero_blr` | 115 | 0 | 25 | 11 |
| 86 | Ping Identity | `greenhouse:pingidentity` | `ok_zero_blr` | 65 | 0 | 25 | 11 |
| 87 | Observe.AI | `greenhouse:observeai` | `ok_zero_blr` | 7 | 0 | 25 | 11 |
| 88 | Contentstack | `greenhouse:contentstack` | `ok_zero_blr` | 14 | 0 | 25 | 11 |
| 93 | SpotDraft | `ashby:spotdraft` | `ok_zero_blr` | 6 | 0 | 25 | 11 |
| 95 | Airwallex | `ashby:airwallex` | `ok_zero_blr` | 524 | 0 | 25 | 11 |
| 96 | Bureau | `ashby:bureau` | `ok_zero_blr` | 18 | 0 | 25 | 11 |
| 97 | Headout | `ashby:headout` | `ok_zero_blr` | 15 | 0 | 25 | 11 |
| 98 | Snowflake | `ashby:snowflake` | `ok_zero_blr` | 400 | 0 | 25 | 11 |
| 100 | Together AI | `greenhouse:togetherai` | `ok_zero_blr` | 81 | 0 | 25 | 11 |
| 101 | Zuora | `greenhouse:zuora` | `ok_zero_blr` | 42 | 0 | 25 | 11 |
| 102 | Project44 | `greenhouse:project44` | `ok_zero_blr` | 8 | 0 | 25 | 11 |
| 105 | Navan | `greenhouse:tripactions` | `ok_zero_blr` | 231 | 0 | 25 | 11 |
| 114 | Dozee | `lever:dozee` | `ok_zero_blr` | 38 | 0 | 25 | 11 |
| 115 | Energy Exemplar | `greenhouse:energyexemplarllc` | `ok_zero_blr` | 40 | 0 | 25 | 11 |
| 7 | Composio | `ashby:composio` | `ok_zero_blr` | 19 | 1 | 25 | 14 |
| 99 | Vonage | `greenhouse:vonage` | `ok_zero_blr` | 22 | 1 | 25 | 12 |
| 10 | Meesho | `lever:meesho` | `ok_zero_blr` | 63 | 0 | 24 | 12 |
| 42 | Airbnb | `greenhouse:airbnb` | `ok_zero_blr` | 198 | 0 | 24 | 12 |
| 62 | Pocket FM | `lever:pocketfm` | `ok_zero_blr` | 9 | 0 | 24 | 12 |
| 63 | Temporal | `ashby:temporal` | `ok_zero_blr` | 98 | 0 | 24 | 12 |
| 9 | Razorpay | `greenhouse:razorpaysoftwareprivatelimited` | `ok_zero_blr` | 23 | 0 | 18 | 15 |
| 124 | Cloudflare | `greenhouse:cloudflare` | `ok_zero_blr` | 543 | 0 | 9 | 9 |
| 125 | Braze | `greenhouse:braze` | `ok_zero_blr` | 389 | 0 | 9 | 9 |
| 126 | Zomato | `smartrecruiters:Zomato1` | `ok_zero_blr` | 3 | 0 | 9 | 9 |
| 129 | AlphaSense | `greenhouse:alphasense` | `ok_zero_blr` | 157 | 0 | 9 | 9 |
| 132 | AB InBev | `smartrecruiters:ABInBev1` | `ok_zero_blr` | 15 | 0 | 9 | 9 |
| 136 | Redis | `ashby:redis` | `ok_zero_blr` | 26 | 0 | 9 | 9 |
| 140 | Get Well Network | `greenhouse:getwellnetwork` | `ok_zero_blr` | 1 | 0 | 8 | 8 |
| 146 | LaunchDarkly | `greenhouse:launchdarkly` | `ok_zero_blr` | 29 | 0 | 8 | 8 |
| 139 | Nexla | `greenhouse:nexla` | `ok_zero_blr` | 7 | 0 | 6 | 8 |
| 162 | ArmorCode | `greenhouse:armorcode` | `ok_zero_blr` | 9 | 0 | 3 | 3 |
| 163 | SIXT R&D | `smartrecruiters:SIXT` | `ok_zero_blr` | 681 | 0 | 3 | 3 |
| 164 | Atlan | `ashby:atlan` | `ok_zero_blr` | 6 | 0 | 3 | 3 |
| 165 | ClarityPay | `ashby:claritypay` | `ok_zero_blr` | 18 | 0 | 3 | 3 |
| 166 | eClinical Solutions | `greenhouse:eclinicalsolutions` | `ok_zero_blr` | 21 | 0 | 3 | 3 |
| 168 | Mesh (Mesh Pay) | `greenhouse:mesh` | `ok_zero_blr` | 27 | 0 | 3 | 3 |
| 174 | AiDASH | `greenhouse:aidashinc` | `ok_zero_blr` | 19 | 0 | 3 | 3 |
| 176 | H&M Group | `smartrecruiters:HMGroup` | `ok_zero_blr` | 1382 | 0 | 3 | 3 |
| 177 | Becton Dickinson (BD) | `smartrecruiters:BectonDickinson2` | `ok_zero_blr` | 109 | 0 | 3 | 3 |
| 178 | Nasdaq | `greenhouse:nasdaq` | `ok_zero_blr` | 133 | 0 | 3 | 3 |
| 179 | Reltio | `greenhouse:reltio` | `ok_zero_blr` | 31 | 0 | 3 | 3 |
| 180 | Verifone | `greenhouse:verifone` | `ok_zero_blr` | 36 | 0 | 3 | 3 |
| 181 | Continental (ContiTech) | `smartrecruiters:ContinentalGroupSectorContiTech` | `ok_zero_blr` | 654 | 0 | 3 | 3 |
| 185 | Channel Factory | `workable:channel-factory` | `ok_zero_blr` | 13 | 0 | 2 | 2 |
| 122 | Couchbase | `greenhouse:couchbaseinc` | `ok_zero_blr` | 21 | 0 | 0 | 9 |
| 172 | Aspora | `ashby:Aspora` | `ok_zero_blr` | 0 | 0 | 0 | 3 |

> **Note:** All **38** currently `weekly` boards are also `ok_zero_blr` (`emp=2–19`, HTTP 200). Consider reviewing whether `Get Well Network` (`f=1`), `Zomato` (`f=3`), `Atlan` (`f=6`), `SpotDraft` (`f=6`), `Super.com` (`f=7`), `Nexla` (`f=7`), `Observe.AI` (`f=7`), `Groww` (`f=8`), `Project44` (`f=8`), `ArmorCode` (`f=9`), `Pocket FM` (`f=9`) need `daily` polling at all — already included above.

---

## 6. Catalog / Seed Cross-Tier Integrity Check

| Table / Entry Type | Seed Count | DB Active Count | Inactive | Dups | Cross-Tier Conflicts | Drift Details |
|---|---:|---:|---:|---:|---:|---|
| `gcc` | 218 | 218 | 0 | 0 | **0** | Exact match |
| `established_product` | 416 | 421 | 0 | 0 | **0** | 5 in DB only: `channel factory` (`auto_watchlist`), `composio` (`auto_watchlist`), `fampay` (`auto_watchlist`), `swift` (`auto_gemini_jd`), `thomson reuters` (`auto_gemini_jd`) — recommend backfilling into seed |
| `service_hint` | 440 | 442 | 0 | 0 | **0** | 2 in DB only: `symphoni hr` (`auto_jd_signal`), `yminds.ai` (`auto_gemini_jd`) — backfill `symphoni hr`; `yminds` replaces/supersedes `yminds.ai` in CSV |
| `healthcare` | 77 | 77 | 0 | 0 | — | 19 keys not in `gcc`/`established_product` (`1mg`, `abbott`, `amgen`, `baxter`, `beckman coulter`, `boston scientific`, `cigna`, `cytiva`, `dexcom`, `elucidata`, `glaxosmithkline`, `healthifyme`, `lilly`, `medgenome`, `merck`, `niramai`, `pfizer`, `resmed`, `unitedhealth`); `dexcom` promoted in CSV |
| `aliases` | 60 | 60 | — | 0 | — | Exact match; 3 orphan targets (`clear`, `firstprinciple appsforbharat`, `jpmorgan chase`); 7 alias keys duplicated in catalog tiers |
| `team_domain` | 27 | 27 | 0 | 0 | — | Exact match |
| `profile` | 418 | 418 | 0 | 0 | — | 11 keys not in `gcc`/`established_product`: `aivar innovations` (IT services leak!), `arcana` (unverified), `belong`, `electrolux group` (alias of `electrolux`), `impact analytics`, `loco`, `plotpix` (seed), `snabbit`, `stackbox`, `synapsewave`, `trendlyne` |
| `profile_blocked` | — | 421 | — | 0 | **0** vs good | 3 compact forms (`citiustech`, `einfochips`, `globallogic`) ARE covered in `service_hint` via spaced/hyphenated forms (`citius tech`, `e-infochips`, `global logic`, matched by compact-alnum len≥6). 24 `service_hint` tokens (generic hints + `symphoni hr`, `yminds.ai`, `vlink`, `sigma allied services`, etc.) not mirrored in `profile_blocked`. |

- **Compact-alnum collisions across/within catalog tiers:** **0**.
- **Protected `applied` jobs check (18 rows):** Job **#597** (`'Jp Morgan And Chase'`, `early_or_unverified`, `applied`, `gmail_alert`) duplicates **#772** (`'JPMorgan Chase'`, `gcc`, `applied`, `serpapi_workday`) — never delete/deactivate either; promoting `jpmorgan chase` fixes classification cleanly.
