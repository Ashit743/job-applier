# Wave 2 Career-Portal Upgrade & Hidden-ATS Probe Report (`audit_20261224_upgrade`)

> **Read-only audit:** No edits were made to `backend/data/job_applier.db`, `company_catalog_seed.json`, or any backend/frontend source file.
> **Outputs:** `portal_upgrades.csv` (83 rows, 15-column schema) and this report.
> **Guardrails honored:** Zero scraping of LinkedIn/Naukri/Indeed/Instahyre/Wellfound/Cutshort, zero CAPTCHA solving, zero direct polling of `*.myworkdayjobs.com`, polite `>=3.0–3.8s` pacing on Eightfold PCSX hosts, `<=2` concurrent per ATS host, and all trap guards excluded (`ashby:scaler`, `ashby:velocity`, `ashby:even`, `ashby:emagine`, `smartrecruiters:PentozTechnology`, `smartrecruiters:AltairEngineeringInc`, `smartrecruiters:mckesson4`, `tevapharm.eightfold.ai`, `careers.se.com`).

---

## 1. Ready-Today Verified Upgrades (Existing Adapters — Zero Code Changes Needed)

| Company | Current Channel | New Channel | Slug / Host | HTTP | Org Verified | BLR / Total | Action |
|---|---|---|---|---:|---|---:|---|
| **Intuitive Surgical** | `jsearch_only` (no watchlist) | `smartrecruiters` | `intuitive` | 200 | `Intuitive` (`plausible=True`) | **24 / 840** | `TRACK_DIRECT_ATS` |
| **American Express** | `jsearch_only` (no watchlist/EP) | `oracle_cloud` | `egug.fa.us2.oraclecloud.com` (`CX_1`) | 200 | `American Express` (linked from `americanexpress.com/en-us/careers/`) | **3 / 10** Software (`India`), **21** Engineer (`India`) | `TRACK_ENTERPRISE_ORACLE` |
| **AstraZeneca** | `workday:astrazeneca` (no EP) | `eightfold_pcsx` | `https://astrazeneca.eightfold.ai` (`domain=astrazeneca.com`) | 200 | `AstraZeneca` (linked from `careers.astrazeneca.com`) | **5 / 21** India (1 for `query=engineer`) | `TRACK_ENTERPRISE_EIGHTFOLD` |
| **Takeda** | `workday:takeda` (no EP) | `sitemap_jsonld` | `https://jobs.takeda.com/sitemap.xml` | 200 | `Takeda Pharmaceuticals` (verified `JobPosting` JSON-LD `True`) | **32 / 3,508** URLs (7 tech/data-like) | `TRACK_ENTERPRISE_SITEMAP_JSONLD` |

### Proof Notes on Ready-Today Upgrades
- **Intuitive Surgical (`smartrecruiters:intuitive`)**: Live Bengaluru roles include `Software QE` (2026-10-05), `Integration Developer` (2026-08-12), `Clinical Data Manager`, `Product Marketing Manager – Single Port (da Vinci SP)`. Confirms real Intuitive Surgical Inc. tenant (not a vendor/unrelated org).
- **American Express (`oracle_cloud`, `egug.fa.us2.oraclecloud.com`, `CX_1`)**: `keyword=Software, location=India` returns `TotalJobsCount=10` (incl. `Dir-Software Engineering`, `Senior Software Engineer I`, `Senior Manager -Tech Ops Engineering` in `Bengaluru, KA, India`). `keyword=Engineer, location=India` returns `TotalJobsCount=21`. Matches `_fetch_oracle_cloud()` verbatim. (Note: `careers.americanexpress.com/errors/404` also references this exact host.)
- **AstraZeneca (`eightfold_pcsx`, `astrazeneca.eightfold.ai`)**: `careers.astrazeneca.com` officially embeds `astrazeneca.eightfold.ai`. `query=""` returns `5` BLR roles (`Statistical Science Director`, `Analyst - Data Scientist`, `Associate Director Data Management`, `Senior Real World Data Statistician I`, `Associate Director I/II, Real World Data Statistics`) and `21` India roles. **Backup:** `https://careers.astrazeneca.com/sitemap.xml` has `5` `/job/bengaluru/` URLs with verified `schema.org JobPosting` JSON-LD `True`.
- **Takeda (`sitemap_jsonld`, `jobs.takeda.com/sitemap.xml`)**: Verified `32` `/job/bengaluru/` URLs out of `3,508` total sitemap locations (e.g., `principal-analyst-decision-science-and-ai-enablement`, `platform-analyst-for-signavio`, `aprimo-and-veeva-operations-analyst`). Sample BLR pages return HTTP 200 with `"@type": "JobPosting"` JSON-LD `True`. Compatible directly with `_fetch_sitemap_jsonld()`.

---

## 2. New-Adapter Candidate & Low/Empty/Non-BLR Verified Feeds

| Company | Current Channel | Discovered Channel | Slug / URL | HTTP | Org Verified | BLR / Total | Action |
|---|---|---|---|---:|---|---:|---|
| **Hasura (PromptQL)** | `jsearch_only` | `gem` (new adapter needed) | `https://api.gem.com/job_board/v0/promptql/job_posts/` | 200 | `PromptQL` (`hasura.io/careers` → `promptql.io/careers`) | **2 / 5** (`Forward Deployed Analyst, Bangalore`, `India - Remote`) | `NEW_ADAPTER_CANDIDATE` |
| **First American India** | `jsearch_only` | `phenom_official` | `https://careers.firstam.com` | 200 | `First American` | **0 / 181** (52 software, all US right now) | `VERIFY_LOW_BLR_ENTERPRISE` |
| **ALLEN Digital** | `jsearch_only` | `workable` | `allen-digital` | 200 (v3) / 429 (v1) | `ALLEN Digital` (`ALLEN Digital - Current Openings`) | **0 / 0** (empty board right now) | `VERIFY_EMPTY_DIRECT_ATS` |
| **PayU** | `jsearch_only` | `lever` | `payugpo` | 200 | `PayU GPO` | **0 / 12** (Poland/Romania only) | `SKIP_NON_BLR_ATS` |

---

## 3. Already Active (Confirmed During Baseline Cross-Check)

- **Optum**: Already active in `enterprise_portals` (`sitemap_jsonld`, `careers.unitedhealthgroup.com/sitemap.xml`, 5.8 MB XML HTTP 200, 3 active jobs); watchlist row stays `custom`.
- **Redis**: Already in watchlist (`ashby:redis`).
- **Cockroach Labs**: Already in watchlist (`greenhouse:cockroachlabs`).
- **PostHog**: Already in watchlist (`ashby:posthog`).

---

## 4. Workday X-Ray Discoveries, Host Corrections & Acquisition Remap (Disabled X-Ray Only)

| Company | Current | Discovered Tenant / Site | Note |
|---|---|---|---|
| **BrowserStack** | `jsearch_only` | `browserstack.wd3.myworkdayjobs.com/External` | **NEW** — embedded on `browserstack.com/careers`. Register X-Ray host only. |
| **Zebra Technologies** | `workday:zebra` (`wd3`) | `zebra.wd501.myworkdayjobs.com/Zebra_careers` | **FIX** — `zebra.com` HTML links `wd501/Zebra_careers` (watchlist & X-Ray list had stale `wd3`!). |
| **McKesson** | trap `smartrecruiters:mckesson4` | `mckesson.wd3.myworkdayjobs.com/External_Careers` | **NEW** — replaces trapped SR slug. Note: `careers.mckesson.com/sitemap.xml` (TalentBrew JSON-LD `True`) has **0 true BLR URLs** (`"india"` matched `indianapolis`/`indiana`!). |
| **First American India** | `jsearch_only` | `firstam.wd1.myworkdayjobs.com/firstamericancareers` | **NEW** — seen in `careers.firstam.com` Phenom `applyUrl`. |
| **Bank of America** | `jsearch_only` | `ghr.wd1.myworkdayjobs.com/lateral-us` | **NEW** — embedded on `careers.bankofamerica.com` (also `bac.avature.net`). |
| **Walmart** | `walmart.wd5.myworkdayjobs.com` | `walmart.wd504.myworkdayjobs.com` | **ADD SHARD** — `wd504` shard observed alongside existing `wd5`. |
| **Target** | `target.wd5.myworkdayjobs.com` | `target.wd5.myworkdayjobs.com/targetcareers` | Confirmed `/targetcareers` site path. |
| **Sprinklr** | `workday:sprinklr` | `sprinklr.wd1.myworkdayjobs.com/careers` | Confirmed `/careers` site path; no Phenom/Eightfold. |
| **Solventum** | `workday:healthcare` | `healthcare.wd1.myworkdayjobs.com/Search` | Confirmed `/Search` site path; `careers.solventum.com` NXDOMAIN. |
| **Genesys** | `workday:genesys` | `genesys.wd1.myworkdayjobs.com/Genesys` | `careers.genesys.com` NXDOMAIN; no Phenom/Eightfold/JSON-LD. |
| **Altair Engineering** | trap `smartrecruiters:AltairEngineeringInc` | `https://jobs.sw.siemens.com/` | **ACQUIRED BY SIEMENS** — `altair.com/careers` 301-redirects to Siemens Digital Industries Software. Jibe `/api/jobs` returned 404. |

---

## 5. Non-Public / Emerging ATS Clusters (Keep JSearch + Gmail Alerts)

- **Kula ATS** (`careers.kula.ai`, Next.js App Router, client-hydrated — candidate future adapter!):
  - **Cashfree**: `https://careers.kula.ai/cashfree` (HTTP 200)
  - **Plum**: `https://careers.kula.ai/plumhq` (HTTP 200)
  - **CleverTap**: `https://careers.kula.ai/clevertap` (HTTP 200)
- **Zoho Recruit** (white-label HTML portals):
  - **Ultrahuman**: `https://ultrahuman.zohorecruit.in/jobs/Careers` (HTTP 200, also has `sitemap.xml`)
  - **HealthPlix**: `https://recruit.healthplix.com/jobs/Careers` (HTTP 200)
  - **Yellow.ai**: `https://careers.yellow.ai/jobs/Careers` (HTTP 200)
- **TurboHire** (client-rendered SPA, no public `/api/jobs` JSON):
  - **Flipkart**: `https://flipkart.turbohire.co`
  - **Setu** & **Pine Labs** (shared Pine Labs Group tenant): `https://pinelabsgroup.turbohire.co`
- **Darwinbox** (SPA, `/ms/candidateapi/job` returns HTTP 403):
  - **Rapido** (`rapido.darwinbox.in`), **Darwinbox** (`dbx.darwinbox.in`), **Perfios** (`perfios.darwinbox.in`), **Moneyview** (`moneyview.darwinbox.in`), **Docon / PharmEasy** (`myhr.darwinbox.in`), **CarDekho** (`careers.cardekho.com/`).
- **Keka**: **Open Financial** (`https://open.money/company/careers`; `bankopen.co` NXDOMAIN).
- **Recruiterflow**: **CoinSwitch** (flagged via search; both `coinswitch.co/careers` and `coinswitch.recruiterflow.com/jobs` returned 404).
- **SuccessFactors / Taleo / BrassRing** (no public JSON API):
  - **Swiss Re** (`career2.successfactors.eu`), **ExxonMobil** (`career4.successfactors.com`), **JLR** (`career5.successfactors.eu`), **Societe Generale** (`socgen.taleo.net`), **Best Buy** (`sjobs.brassring.com`).
- **Custom / Bot-Gated / 403 / 404 / Timeout** (remain JSearch + Gmail Alerts):
  - Watchlisted custom: **Juspay** (`joinus.juspay.in`, 582B JS shell), **Zepto** (`zepto.com/careers` & `zeptonow.com/careers` HTTP 202 bot challenge).
  - Enterprise/GCC: **Goldman Sachs** (`higher.gs.com/results`, custom Oracle Cloud wrapper with no exposed `fa.*` host), **Salesforce** (`wd12` X-Ray), **Carl Zeiss** (`wd3` X-Ray), **Teva** (404; trap guard respected), **HSBC** (`mycareer.hsbc.com` NXDOMAIN), **Caterpillar** (403), **Revolut** (403), **Uber** (403), **Google** (`careers.google.com`), **D. E. Shaw** (static sitemap only).
  - Product/HealthTech/FinTech: **Chargebee**, **Urban Company**, **Even Healthcare** (404; trap guard respected), **Orange Health** (404; `join.com` 0 parsed links), **Tata 1mg** (404), **Innovaccer**, **Amagi**, **BharatPe**, **Zerodha**, **Udaan** (timeout), **KreditBee**, **Rupeek**, **Stable Money** (404), **Gojek / GoTo**, **Tally Solutions**, **Oolka** (SSL error), **Finnable** (500), **5C Network**, **Medi Assist**, **Fi Money** (`lever:epifi` empty `[]`), **Myntra** (timeout), **MakeMyTrip**, **Dream11**, **Nutanix** (403), **Netcore Unbxd** (403/404), **SymphonyAI**, **IDrive**.

---

## 6. Rejected False Positives & Traps (Do NOT Link)

| Candidate | Reason Rejected |
|---|---|
| `breezy:google` | Fake/unrelated tenant — `Portofino Bakery` (Saanichton, BC, Canada) |
| `bamboohr:zepto` | Demo/unrelated tenant (4 generic roles, null locations) |
| `bamboohr:salesforce` | Demo/unrelated tenant (Mayfair/Berlin/Marseille roles) |
| `bamboohr:walmart` | Demo/unrelated tenant (Mayfaird/Lindon/Sydney roles) |
| `lever:zeiss` | Test/abandoned sandbox (3 SF roles including title `"323232"`) |
| `smartrecruiters:symphonyai` | Abandoned board (1 stale `"CEO"` role from 2018) |
| `lever:epifi` (Fi Money) | Empty legacy board (`[]`, HTML title `Workloom`, `is_slug_plausible=False`) |
| `lever:payugpo` (PayU) | Legit EU entity (`PayU GPO`), 0 BLR / 12 Poland-Romania roles |
| `careers.mckesson.com/sitemap.xml` | 0 true Bengaluru URLs (`"india"` matched `indianapolis`/`indiana`) |
| Pre-existing trap guards | `ashby:scaler`, `ashby:velocity`, `ashby:even`, `ashby:emagine`, `smartrecruiters:PentozTechnology`, `smartrecruiters:AltairEngineeringInc`, `smartrecruiters:mckesson4`, `tevapharm.eightfold.ai`, `careers.se.com` (never linked) |
