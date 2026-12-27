# Wave 2 Live Verification, Deduplication & Merge Report (`audit_20261224_merged`)

> **STRICT READ-ONLY MODE (`AUTO_APPLY = false`):** Zero edits were made to `backend/data/job_applier.db`, `backend/app/data/company_catalog_seed.json`, or any file in `backend/app/` or `frontend/`.
> **Outputs:** [`blr_companies_audit_next.csv`](file:///C:/Users/Ashit/.gemini/antigravity/scratch/job-applier/exports/audit_run_20261224/blr_companies_audit_next.csv) (15 columns, UTF-8, `conflicts: 0` verified via `--dry-run`) and this report.
> **Guardrails honored:** Zero scraping of LinkedIn/Naukri/Indeed/Instahyre/Wellfound/Cutshort, zero CAPTCHA solving, zero direct polling of `*.myworkdayjobs.com`, `3.0–4.2s` jittered pacing on Eightfold hosts, single polite request max on Workable (no 429 retry hammering), and all 17 trap/false-positive slugs blocked.

## 1. Executive Summary & Action Counts

| Metric | Count |
|---|---:|
| Total input rows across 8 CSVs | **421** |
| Rows deduplicated/merged across corridors & hygiene/upgrades | **20** (in 20 groups; +1 split `The Nielsen Company` vs `NielsenIQ`) |
| Excluded rows (`SKIP_WETLAB_HEAVY` / `SKIP_NON_BLR_ATS`) | **4** |
| Cleanly baseline-covered rows dropped (`ALREADY_ACTIVE_*` / `KEEP_*` / `CONFIRM_*` / `REMAP_*`) | **70** |
| **Final merged unique rows in `blr_companies_audit_next.csv`** | **328** |
| — `TRACK_DIRECT_ATS` | **52** (`greenhouse`: 14, `ashby`: 27, `smartrecruiters`: 6, `lever`: 2, `workable`: 2, `recruitee`: 1) |
| — `TRACK_ENTERPRISE_PORTAL` (existing `enterprise_sync.py` adapters only) | **7** |
| — `TRACK_XRAY_OR_JSEARCH` | **145** |
| — `TRACK_CATALOG_LOW_PRIORITY` | **52** |
| — `BLOCK_SERVICE` | **72** |
| Rows with `healthcare_badge=yes` | **46** |
| Category split | `gcc`: 102 · `established_product`: 154 · `service`: 72 |
| Cross-CSV / Baseline tier conflicts | **0** |
| Live probes evaluated (60 Direct + 10 Enterprise + 2 Gem + 2 re-checked splits/fixes) | **74** (`verified_daily`: **39**, `verified_weekly`: **20**, `demoted`: **13**, `rejected_collision`: **0**, `new_adapter_candidate`: **2**) |

---

## 2. Live-Verified Direct ATS & Enterprise Portal Table

> **`Counts` legend:** Direct ATS = `BLR_eng / BLR / Total` (`IN` column = `IN_eng / IN_total`). Enterprise Oracle Cloud = `BLR_eng_p1 / BLR_p1 / IN_sw_total`. Eightfold = `BLR_eng_p1 / BLR_p1 / avail` (`AstraZeneca` empty query returned 5 BLR bio/stats roles). Takeda Sitemap = `tech_BLR_urls / BLR_urls / total_sitemap_urls`.

| Company | Orig ATS:Slug | Final Action | Final Channel:Slug | HTTP | Returned Org | Plausible | BLR_eng/BLR/Tot | IN_eng/IN | Cadence | Status | Sample Roles / Notes |
|---|---|---|---|---:|---|---|---:|---:|---|---|---|
| **Abnormal AI** | `ashby:abnormal.ai` | `TRACK_DIRECT_ATS` | `ashby:abnormal.ai` | 200 | `Abnormal.ai` | True | 6/7/76 | 6/8 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru, India - H]Senior Software Engineer - Multi-Product Platform; Senior Software Engineer - Multi-Product Platform |
| **American Express** | `oracle_cloud:egug.fa.us2.oraclecloud.com&#124;CX_1` | `TRACK_ENTERPRISE_PORTAL` | `oracle_cloud:egug.fa.us2.oraclecloud.com&#124;CX_1` | 200 | `egug.fa.us2.oraclecloud.com` | True | 2/3/10(IN) | 10 SW | `daily` | `VERIFIED_DAILY` | Dir-Software Engineering; Senior Software Engineer I |
| **Broccoli AI** | `ashby:broccoli` | `TRACK_DIRECT_ATS` | `ashby:broccoli` | 200 | `Broccoli AI` | True | 2/2/17 | 2/2 | `daily` | `VERIFIED_DAILY` | [IN:Bangalore, India]Software Development Engineer III, Bangalore; Software Development Engineer III, Bangalore |
| **Cambium Networks** | `lever:cambiumnetworks` | `TRACK_DIRECT_ATS` | `lever:cambiumnetworks` | 200 | `Cambium Networks` | True | 1/2/3 | 1/0 | `daily` | `VERIFIED_DAILY` | [non-eng]Accounts Receivable Specialist; DevOps Engineer |
| **Collinear AI** | `ashby:collinear-ai` | `TRACK_DIRECT_ATS` | `ashby:collinear-ai` | 200 | `Collinear AI` | True | 5/5/19 | 5/5 | `daily` | `VERIFIED_DAILY` | [IN:Sunnyvale, Californi]MTS - Research Scientist Internship ; MTS - Research Scientist Internship  |
| **CrashPlan** | `greenhouse:crashplan` | `TRACK_DIRECT_ATS` | `greenhouse:crashplan` | 200 | `CrashPlan` | True | 2/2/3 | 2/0 | `daily` | `VERIFIED_DAILY` | DevOps Engineer; Senior Java Developer |
| **Cyberhaven** | `ashby:cyberhaven` | `TRACK_DIRECT_ATS` | `ashby:cyberhaven` | 200 | `Cyberhaven` | True | 8/8/28 | 9/9 | `daily` | `VERIFIED_DAILY` | [IN:India Remote / Roman]Software Engineer (MacOS Endpoint); [IN:Bangalore / EU Remot]Senior/ Staff Software Engineer (Data Processing) |
| **Definitive Healthcare India (Analytical Wizards)** | `greenhouse:definitivehcindia` | `TRACK_DIRECT_ATS` | `greenhouse:definitivehcindia` | 200 | `Definitive Healthcare, India` | True | 1/7/7 | 1/0 | `daily` | `VERIFIED_DAILY` | Lead Backend Developer  |
| **Dexcom** | `eightfold_pcsx:https://dexcom.eightfold.ai` | `TRACK_ENTERPRISE_PORTAL` | `eightfold_pcsx:https://dexcom.eightfold.ai&#124;dexcom.com` | 200 | `dexcom.eightfold.ai` | True | 4/10/23(p1) | n/a | `daily` | `VERIFIED_DAILY` | SWE II-III DevX; Sr Software QA Engineer |
| **Ema** | `ashby:ema` | `TRACK_DIRECT_ATS` | `ashby:ema` | 200 | `Ema` | True | 8/12/38 | 8/13 | `daily` | `VERIFIED_DAILY` | [IN:India - Bengaluru]Solutions Architect; Solutions Architect |
| **Emergent Labs** | `greenhouse:emergentlabsinc` | `TRACK_DIRECT_ATS` | `greenhouse:emergentlabsinc` | 200 | `Emergent Labs` | True | 8/20/22 | 8/0 | `daily` | `VERIFIED_DAILY` | [non-eng]Analytics & Data Science Leader; [non-eng]Business Development Representative - Enterprise |
| **Enterpret** | `greenhouse:enterpret` | `TRACK_DIRECT_ATS` | `greenhouse:enterpret` | 200 | `Enterpret` | True | 5/8/16 | 5/0 | `daily` | `VERIFIED_DAILY` | Applied AI Research Engineer; [Backend, Onsite] Software Engineering Intern |
| **Fortanix** | `workable:fortanix` | `TRACK_DIRECT_ATS` | `workable:fortanix` | 200 | `Fortanix` | True | 1/2/17 | 1/3 | `daily` | `VERIFIED_DAILY` | [non-eng]Technical Recruiter (Bangalore, Hybrid); Senior Software Engineer - Backend |
| **Genera** | `ashby:genera` | `TRACK_DIRECT_ATS` | `ashby:genera` | 200 | `Genera` | True | 1/1/4 | 1/1 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru]Software Engineer; Software Engineer |
| **Granica** | `ashby:granica` | `TRACK_DIRECT_ATS` | `ashby:granica` | 200 | `Granica` | True | 1/1/10 | 1/1 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru Urban]Software Engineer, Data Platform (Bengaluru); Software Engineer, Data Platform (Bengaluru) |
| **Hinge Health** | `ashby:hingehealth` | `TRACK_DIRECT_ATS` | `ashby:hinge-health` | 200 | `Hinge Health Jobs` | True | 4/4/76 | 4/0 | `daily` | `VERIFIED_DAILY` | Staff Software Engineer- Backend; Staff Software Engineer |
| **Instead** | `greenhouse:instead` | `TRACK_DIRECT_ATS` | `greenhouse:instead` | 200 | `Instead` | True | 1/2/15 | 1/0 | `daily` | `VERIFIED_DAILY` | [non-eng]Events Coordinator; Software Engineer (Bangalore) |
| **Intuitive Surgical** | `smartrecruiters:intuitive` | `TRACK_DIRECT_ATS` | `smartrecruiters:intuitive` | 200 | `Intuitive` | True | 2/24/840 | 2/56 | `daily` | `VERIFIED_DAILY` | [non-eng]Regulatory Affairs and Quality Assurance Specialist; [non-eng]Product Marketing Manager – Single Port (da Vinci SP) |
| **KoiReader Technologies** | `smartrecruiters:KoiReaderTechnologies` | `TRACK_DIRECT_ATS` | `smartrecruiters:KoiReaderTechnologies` | 200 | `KoiReader Technologies` | True | 7/8/8 | 7/8 | `daily` | `VERIFIED_DAILY` | [non-eng]Computer Vision Engineer; [non-eng]Pre-Sales and Marketing Manager |
| **Korza.ai** | `ashby:korza` | `TRACK_DIRECT_ATS` | `ashby:korza` | 200 | `Korza` | True | 1/4/4 | 1/4 | `daily` | `VERIFIED_DAILY` | [non-eng]Product Manager; [non-eng]AutoCad Engineer |
| **Legion Technologies** | `greenhouse:legion` | `TRACK_DIRECT_ATS` | `greenhouse:legion` | 200 | `Legion` | True | 4/10/22 | 4/0 | `daily` | `VERIFIED_DAILY` | Full Stack Senior Software Engineer; Senior Software Engineer, Labor Planning & Forecasting |
| **Level AI** | `ashby:level-ai` | `TRACK_DIRECT_ATS` | `ashby:level-ai` | 200 | `Level AI` | True | 4/4/12 | 11/11 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru, India / N]Principal Machine Learning Engineer; Principal Machine Learning Engineer |
| **Lyzr** | `ashby:lyzr` | `TRACK_DIRECT_ATS` | `ashby:lyzr` | 200 | `Lyzr Inc.` | True | 2/5/22 | 8/17 | `daily` | `VERIFIED_DAILY` | [non-eng]UI Designer; [IN:India]Enterprise Architect (Post Sales) |
| **Meraki Labs (Nurix AI)** | `ashby:meraki-labs` | `TRACK_DIRECT_ATS` | `ashby:meraki-labs` | 200 | `Meraki-Labs` | True | 6/16/20 | 6/17 | `daily` | `VERIFIED_DAILY` | [non-eng]Founding Product Manager - myRico; [non-eng]Senior Accountant |
| **Merge Money** | `ashby:mergemoney` | `TRACK_DIRECT_ATS` | `ashby:mergemoney` | 200 | `Merge Money Ltd.` | True | 1/2/10 | 1/2 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru]Frontend Engineer - Fintech; Frontend Engineer - Fintech |
| **Pearson** | `oracle_cloud:https://hccz.fa.em3.oraclecloud.com` | `TRACK_ENTERPRISE_PORTAL` | `oracle_cloud:hccz.fa.em3.oraclecloud.com&#124;CX_1` | 200 | `hccz.fa.em3.oraclecloud.com` | True | 19/26/34(IN) | 34 SW | `daily` | `VERIFIED_DAILY` | Senior Software Engineer; Software Engineer III |
| **Pravah** | `ashby:pravah` | `TRACK_DIRECT_ATS` | `ashby:pravah` | 200 | `Pravāh` | True | 1/4/6 | 1/5 | `daily` | `VERIFIED_DAILY` | [non-eng]Power Systems Distribution Specialist; [non-eng]Weather Scientist (Numerical Weather Prediction) |
| **Prodigal** | `greenhouse:prodigal` | `TRACK_DIRECT_ATS` | `greenhouse:prodigal` | 200 | `Prodigal` | True | 1/6/9 | 1/0 | `daily` | `VERIFIED_DAILY` | [non-eng]AI Deployment Lead (Bengaluru); Applied AI Engineer |
| **Ripple Street** | `ashby:ripplestreet` | `TRACK_DIRECT_ATS` | `ashby:ripplestreet` | 200 | `Ripple Street` | True | 1/1/3 | 1/1 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru]Senior Software Engineer, Full Stack; Senior Software Engineer, Full Stack |
| **SAIGroup (TeraRecon)** | `greenhouse:saigroup` | `TRACK_DIRECT_ATS` | `greenhouse:saigroup` | 200 | `SAIGroup` | True | 5/9/10 | 5/0 | `daily` | `VERIFIED_DAILY` | [non-eng]Assistant Manager - Human Resources; [non-eng]Consultant - Radiologist (Part Time) |
| **Saviynt** | `lever:saviynt` | `TRACK_DIRECT_ATS` | `lever:saviynt` | 200 | `Saviynt` | True | 3/14/61 | 3/0 | `daily` | `VERIFIED_DAILY` | [non-eng]Accounting Manager; [non-eng]Accounting Specialist |
| **Supa Health** | `ashby:supa` | `TRACK_DIRECT_ATS` | `ashby:supa` | 200 | `Supa` | True | 2/2/3 | 2/2 | `daily` | `VERIFIED_DAILY` | [IN:Bangalore]Staff Software Engineer (India); Staff Software Engineer (India) |
| **Tejas Networks** | `oracle_cloud:https://iablcp.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/TejasNetworks` | `TRACK_ENTERPRISE_PORTAL` | `oracle_cloud:iablcp.fa.ocs.oraclecloud.com&#124;TejasNetworks` | 200 | `iablcp.fa.ocs.oraclecloud.com` | True | 7/20/21(IN) | 21 SW | `daily` | `VERIFIED_DAILY` | Product Architect; Staff Engineer |
| **Tether Operations** | `recruitee:tether` | `TRACK_DIRECT_ATS` | `recruitee:tether` | 200 | `Tether Operations Limited` | True | 4/7/195 | 4/10 | `daily` | `VERIFIED_DAILY` | AI Research Engineer (Multi-Modal Agents); Frontend Desktop Engineer |
| **The Nielsen Company** | `smartrecruiters:TheNielsenCompany` | `TRACK_DIRECT_ATS` | `smartrecruiters:TheNielsenCompany` | 200 | `The Nielsen Company` | True | 10/47/135 | 13/66 | `daily` | `VERIFIED_DAILY` | Principal Member Technical Staff; Android Engineer - MTS 2/3 |
| **UiPath** | `ashby:uipath` | `TRACK_DIRECT_ATS` | `ashby:uipath` | 200 | `UiPath` | True | 1/7/101 | 1/7 | `daily` | `VERIFIED_DAILY` | [non-eng]Principal Expert, US Insurance Industry; [non-eng]Principal Finance Process Expert – Office of the CFO |
| **WisdomAI** | `ashby:wisdom-ai` | `TRACK_DIRECT_ATS` | `ashby:wisdom-ai` | 200 | `Wisdom AI` | True | 2/7/21 | 2/7 | `daily` | `VERIFIED_DAILY` | [IN:Bengaluru]Software Engineer, Platforms; Software Engineer, Platforms |
| **PriceLabs** | `workable:pricelabs` | `TRACK_DIRECT_ATS` | `workable:pricelabs` | 200 | `PriceLabs` | True | 0/3/20 | 2/7 | `daily` | `VERIFIED_DAILY_INDIA_REMOTE` | Infrastructure Engineer (Linux / SRE) (Remote); Data Scientist (Remote) |
| **SigNoz** | `ashby:signoz` | `TRACK_DIRECT_ATS` | `ashby:signoz` | 200 | `SigNoz` | True | 0/0/17 | 3/16 | `daily` | `VERIFIED_DAILY_INDIA_REMOTE` | [IN:India]Staff Software Engineer - Frontend; [IN:India]Staff Backend Engineer - Core |
| **AstraZeneca** | `eightfold_pcsx:https://astrazeneca.eightfold.ai&#124;astrazeneca.com` | `TRACK_ENTERPRISE_PORTAL` | `eightfold_pcsx:https://astrazeneca.eightfold.ai&#124;astrazeneca.com` | 200 | `astrazeneca.eightfold.ai` | True | 0/5(empty)/21 | 5/21 | `weekly` | `VERIFIED_WEEKLY` | Analyst - Data Scientist; Statistical Science Dir |
| **Blend Labs** | `greenhouse:blend` | `TRACK_DIRECT_ATS` | `greenhouse:blend` | 200 | `Blend` | True | 0/0/8 | 0/0 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Clueso** | `ashby:clueso` | `TRACK_DIRECT_ATS` | `ashby:clueso` | 200 | `Clueso` | True | 0/2/3 | 0/2 | `weekly` | `VERIFIED_WEEKLY` | [non-eng]Senior Product Designer; [non-eng]Performance Marketer |
| **Commure** | `ashby:commure` | `TRACK_DIRECT_ATS` | `ashby:commure` | 200 | `Commure` | True | 0/0/64 | 2/8 | `weekly` | `VERIFIED_WEEKLY` | [IN:Gurugram, India]Security Engineer, Threat & Vulnerability Manageme; [IN:Gurugram, India]Software Engineer (India) |
| **ConcertAI** | `greenhouse:concertai` | `TRACK_DIRECT_ATS` | `greenhouse:concertai` | 200 | `ConcertAI` | True | 0/0/12 | 0/0 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Cyware** | `greenhouse:cyware` | `TRACK_DIRECT_ATS` | `greenhouse:cyware` | 200 | `Cyware` | True | 0/0/6 | 0/0 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Datacor** | `greenhouse:datacor` | `TRACK_DIRECT_ATS` | `greenhouse:datacor` | 200 | `Datacor` | True | 0/0/9 | 0/0 | `weekly` | `VERIFIED_WEEKLY` |  |
| **DevRev** | `greenhouse:devrev` | `TRACK_DIRECT_ATS` | `greenhouse:devrev` | 200 | `DevRev` | True | 0/1/2 | 0/0 | `weekly` | `VERIFIED_WEEKLY` | [non-eng]Sales Development Representative |
| **Eaton** | `eightfold_pcsx:https://eaton.eightfold.ai` | `TRACK_ENTERPRISE_PORTAL` | `eightfold_pcsx:https://eaton.eightfold.ai&#124;eaton.com` | 200 | `eaton.eightfold.ai` | True | 1/1/1 | n/a | `weekly` | `VERIFIED_WEEKLY` | Solution Architect - Datacenter |
| **Fleek** | `ashby:fleek` | `TRACK_DIRECT_ATS` | `ashby:fleek` | 200 | `Fleek` | True | 0/0/10 | 0/2 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Giga** | `ashby:gigaml` | `TRACK_DIRECT_ATS` | `ashby:gigaml` | 200 | `Giga` | True | 0/1/33 | 0/1 | `weekly` | `VERIFIED_WEEKLY` | [non-eng]Operations Manager |
| **Human Archive** | `ashby:humanarchive` | `TRACK_DIRECT_ATS` | `ashby:humanarchive` | 200 | `Human Archive` | True | 0/0/19 | 0/9 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Mitsogo (Hexnode)** | `greenhouse:mitsogoinc` | `TRACK_DIRECT_ATS` | `greenhouse:mitsogoinc` | 200 | `Mitsogo Inc` | True | 0/2/39 | 2/0 | `weekly` | `VERIFIED_WEEKLY` | [non-eng]Implementation Specialist; [non-eng]Presales Consultant |
| **NielsenIQ (NIQ)** | `smartrecruiters:TheNielsenCompany` | `TRACK_DIRECT_ATS` | `smartrecruiters:NielsenIQ` | 200 | `NielsenIQ` | True | 0/0/434 | 0/73 | `weekly` | `VERIFIED_WEEKLY` |  |
| **Reo.Dev** | `ashby:reo-dev` | `TRACK_DIRECT_ATS` | `ashby:reo-dev` | 200 | `Reo.Dev` | True | 0/9/9 | 0/9 | `weekly` | `VERIFIED_WEEKLY` | [non-eng]Technical Account Manager; [non-eng]Growth Marketing Intern |
| **Sieve** | `ashby:sieve` | `TRACK_DIRECT_ATS` | `ashby:sieve` | 200 | `Sieve` | True | 0/0/37 | 1/4 | `weekly` | `VERIFIED_WEEKLY` | [IN:India]Platform Support Engineer - Vendor Platform |
| **Takeda** | `sitemap_jsonld:https://jobs.takeda.com/sitemap.xml` | `TRACK_ENTERPRISE_PORTAL` | `sitemap_jsonld:https://jobs.takeda.com/sitemap.xml` | 200 | `jobs.takeda.com` | True | 13tech/41/3508 | 41 BLR URLs | `weekly` | `VERIFIED_WEEKLY` | 3/3 JobPosting JSON-LD=True (aprimo-and-veeva, etc.) |
| **Ontologize** | `ashby:ontologize` | `TRACK_DIRECT_ATS` | `ashby:ontologize` | 200 | `Ontologize` | True | 1/2/4 | 1/2 | `weekly` | `VERIFIED_WEEKLY_BORDERLINE` | [non-eng]Technical Instructor — Palantir Foundry & AIP / Bengalu; [IN:Bangalore]Technical Content & Curriculum Developer - Palanti |
| **Brady Corporation** | `smartrecruiters:BradyCorporation` | `TRACK_DIRECT_ATS` | `smartrecruiters:BradyCorporation` | 200 | `(empty)` | True | 0/0/0 | 0/0 | `weekly` | `VERIFIED_WEEKLY_EMPTY` |  |
| **Netradyne** | `smartrecruiters:Netradyne` | `TRACK_DIRECT_ATS` | `smartrecruiters:Netradyne` | 200 | `(empty)` | True | 0/0/0 | 0/0 | `weekly` | `VERIFIED_WEEKLY_EMPTY` |  |
| **Hasura (PromptQL)** | `gem:https://api.gem.com/job_board/v0/promptql/job_posts/` | `TRACK_XRAY_OR_JSEARCH` | `gem:https://api.gem.com/job_board/v0/promptql/job_posts/` | 200 | `PromptQL` | True | 0/2/5 | 2 IN | `weekly` | `NEW_ADAPTER_CANDIDATE` | Forward Deployed Analyst, Bangalore; Talent Community |
| **SoundHound AI** | `gem:https://api.gem.com/job_board/v0/soundhound/job_posts/` | `TRACK_XRAY_OR_JSEARCH` | `gem:https://api.gem.com/job_board/v0/soundhound/job_posts/` | 200 | `SoundHound` | True | 0/0/7 | 0 IN | `weekly` | `NEW_ADAPTER_CANDIDATE` | 0 India/BLR roles currently |
| **ALLEN Digital** | `workable:allen-digital` | `TRACK_CATALOG_LOW_PRIORITY` | `workable:allen-digital` | 200 | `ALLEN Digital` | True | 0/0/0 | 0 IN | `weekly` | `DEMOTED_EMPTY_BOARD` | 0/0 jobs (prior v1 widget 429) |
| **ArisGlobal** | `smartrecruiters:ArisGlobal` | `TRACK_XRAY_OR_JSEARCH` | `custom_portal:https://www.arisglobal.com/careers/` | 200 | `(empty)` | True | 0/0/0 | 0/0 | `weekly` | `DEMOTED_EMPTY_REDIRECT` |  |
| **Augmedix** | `smartrecruiters:Augmedix` | `TRACK_CATALOG_LOW_PRIORITY` | `smartrecruiters:Augmedix` | 200 | `(empty)` | True | 0/0/0 | 0/0 | `weekly` | `DEMOTED_EMPTY_BORDERLINE` |  |
| **Caxton Associates** | `workable:caxton-associates` | `TRACK_XRAY_OR_JSEARCH` | `jsearch_and_probe:caxton-associates` | 404 | `` | None | 0/0/0 | 0/0 | `weekly` | `DEMOTED_HTTP_404` |  |
| **Convergint** | `oracle_cloud:https://www.convergint.com/careers` | `TRACK_XRAY_OR_JSEARCH` | `custom_portal:https://www.convergint.com/careers` | 200 | `www.convergint.com` | None | n/a | n/a | `weekly` | `DEMOTED_NO_ORACLE_HOST` | HTML exposes 0 oraclecloud.com hosts |
| **DexCare** | `lever:dexcare` | `TRACK_XRAY_OR_JSEARCH` | `jsearch_and_probe:dexcare` | 404 | `` | None | 0/0/0 | 0/0 | `weekly` | `DEMOTED_HTTP_404` |  |
| **DP World** | `oracle_cloud:https://careers.dpworld.com` | `TRACK_XRAY_OR_JSEARCH` | `custom_portal:https://www.dpworld.com/en/careers` | 0 | `careers.dpworld.com` | None | n/a | n/a | `weekly` | `DEMOTED_NXDOMAIN` | careers/jobs.dpworld.com NXDOMAIN; www.dpworld.com/en/careers has 0 Oracle hosts |
| **First American India** | `phenom_official:https://careers.firstam.com` | `TRACK_XRAY_OR_JSEARCH` | `workday_xray:firstam.wd1.myworkdayjobs.com/firstamericancareers` | 200 | `careers.firstam.com` | True | 0/0/54(glob) | 0 IN | `weekly` | `DEMOTED_0_IN_WD_FOUND` | New WD host firstam.wd1.myworkdayjobs.com/firstamericancareers |
| **Ivanti** | `greenhouse:ivanti` | `TRACK_XRAY_OR_JSEARCH` | `jsearch_and_probe:ivanti` | 404 | `` | None | 0/0/0 | 0/0 | `weekly` | `DEMOTED_HTTP_404` |  |
| **Lumen Technologies** | `phenom_official:https://jobs.lumen.com/global/en/india` | `TRACK_XRAY_OR_JSEARCH` | `custom_portal:https://jobs.lumen.com/global/en/india` | 405 | `jobs.lumen.com` | None | n/a | n/a | `weekly` | `DEMOTED_HTTP_405` | POST /widgets & /global/en/widgets HTTP 405; phenom_marker=False |
| **Scapia** | `workable:scapia` | `TRACK_CATALOG_LOW_PRIORITY` | `workable:scapia` | 200 | `Scapia` | True | 0/0/0 | 0 IN | `weekly` | `DEMOTED_EMPTY_BOARD` | 0/0 jobs (prior 429 resolved w/ single polite POST v3) |
| **Soulside AI** | `ashby:soulside` | `TRACK_XRAY_OR_JSEARCH` | `jsearch_and_probe:soulside` | 404 | `` | None | 0/0/0 | 0/0 | `weekly` | `DEMOTED_HTTP_404` |  |
| **Teragonia** | `workable:teragonia` | `TRACK_CATALOG_LOW_PRIORITY` | `workable:teragonia` | 200 | `Teragonia` | True | 0/0/0 | 0/0 | `weekly` | `DEMOTED_EMPTY_BORDERLINE` |  |

---

## 3. `import_blr_corridor_csv.py` Adapter Gaps (BEFORE `--apply`!)

Inspected [`import_blr_corridor_csv.py`](file:///C:/Users/Ashit/.gemini/antigravity/scratch/job-applier/backend/scripts/import_blr_corridor_csv.py) lines 176–448 (`probe_direct_ats`) and lines 715–730 (`run_import`):

| ATS Type | Rows in CSV | Supported in `probe_direct_ats`? | Supported in `ats_sync.py`? | Action Needed Before `--apply` |
|---|---:|---|---|---|
| `greenhouse` | 14 | ✅ Yes | ✅ Yes | Ready today |
| `ashby` | 27 | ✅ Yes | ✅ Yes | Ready today |
| `smartrecruiters` | 6 | ✅ Yes | ✅ Yes | Ready today (note: empty `BradyCorporation`/`Netradyne` return `SKIP_EMPTY`) |
| `lever` | 2 | ❌ **No** (`SKIP_UNSUPPORTED`) | Yes (`ats_sync.py`) | **Add `lever` / `lever_eu` probe & `careers_url` mapping** to `import_blr_corridor_csv.py` (Saviynt, Cambium Networks) |
| `workable` | 2 | ❌ **No** (`SKIP_UNSUPPORTED`) | Yes (`ats_sync.py`) | **Add `workable` v3 probe & `careers_url` mapping** to `import_blr_corridor_csv.py` (Fortanix, PriceLabs) |
| `recruitee` | 1 | ❌ **No** (`SKIP_UNSUPPORTED`) | Yes (`ats_sync.py`) | **Add `recruitee` probe & `careers_url` mapping** to `import_blr_corridor_csv.py` (Tether Operations) |
| `eightfold_pcsx` / `oracle_cloud` / `sitemap_jsonld` | 7 | `eightfold_pcsx` probe only (not auto-inserted) | ✅ Yes (`enterprise_sync.py`) | Register verified portals manually in `enterprise_sync.py` (`Dexcom`, `Eaton`, `AstraZeneca`, `American Express`, `Tejas Networks`, `Pearson`, `Takeda`) |

### New Adapter Candidates (`gem`)
| Company | Endpoint | HTTP | Live Counts | Note |
|---|---|---:|---|---|
| **Hasura (PromptQL)** | `https://api.gem.com/job_board/v0/promptql/job_posts/` | 200 | 2 BLR / 5 total (0 SWE eng; `Forward Deployed Analyst, Bangalore` + Talent Community) | Emitted as `TRACK_XRAY_OR_JSEARCH` (`gem`) in CSV; build Gem adapter if future SWE roles open |
| **SoundHound AI** | `https://api.gem.com/job_board/v0/soundhound/job_posts/` | 200 | 0 India/BLR / 7 total | Emitted as `TRACK_XRAY_OR_JSEARCH` (`gem`) in CSV; monitor weekly |

*Also noted non-adapter portals normalized to `TRACK_XRAY_OR_JSEARCH`:* `Xerox` (`avature`), `SiMa.ai` (`jobvite`), `WeWork India` (`kula` — shares ATS family with `Cashfree`/`Plum`/`CleverTap`!), `FM (FM Global)` (`icims`), `Workplace Options` (`jazzhr`), `SafePaaS` (`bamboohr`), `EssilorLuxottica` (`successfactors`).

---

## 4. Critical Code / Canonicalization Findings & Recommended Aliases

1. **P0 Collision — `Rocket Software` vs `Rocket India` (`Rocket Companies`):** Exact backend `canonicalize_company_name()` strips **both** `"Rocket Software"` and `"Rocket India"` to **`"rocket"`**! They are completely unrelated companies (`rocket.wd5.myworkdayjobs.com/rocket_careers` vs `myrocketcareer.com`, active job #459). In CSV, `Rocket India` uses `canonical_key="rocket companies"` to prevent merging. Add alias `'rocket india' -> 'rocket companies'` **and** fix `_CORP_SUFFIX_RE` / stop stripping `software` or `india` when ambiguous.
2. **Short Stripped Keys (False-Positive Risk in `classifier.py` & `import_blr_corridor_csv.py`):** `canonicalize_company_name()` strips corporate suffixes on `BT Group` → **`bt`** (2 chars), `FM Global` → **`fm`** (2 chars), `ASM Technologies` → **`asm`** (3 chars), `TMF Group` → **`tmf`** (3 chars), `Rarr Technologies` → **`rarr`** (4 chars — hygiene comment explicitly wanted full name!), `IGT Solutions` → **`igt`** (3 chars), `HID Global` → **`hid`** (3 chars), `o9 Solutions` → **`o9`** (2 chars). Because `import_blr_corridor_csv.py` calls `_normalize_key()` → `canonicalize_company_name()`, `--apply` would insert those stripped short keys unless `_normalize_key` preserves them (or `classifier.py` lines 141 & 146 are switched to `_matches_company_token()` first!).
3. **Trailing punctuation bug:** `canonicalize_company_name("accord software & systems")` returns **`"accord software &"`**. Cleaned to `accord software` in CSV.
4. **SmartRecruiters Split — `NielsenIQ (NIQ)` vs `The Nielsen Company`:** Whitefield linked `NielsenIQ (NIQ)` to `smartrecruiters:TheNielsenCompany`, which fails `is_slug_plausible_for_company()` (`False`!) because `The Nielsen Company` is the legacy media measurement company (**135 tot, 47 BLR, 10+ BLR eng**), while **`smartrecruiters:NielsenIQ`** is a separate live board (**434 tot, 73 IN, 0 BLR**, `plausible=True`). Both are now emitted accurately in CSV (`The Nielsen Company` daily, `NielsenIQ` weekly)!
5. **Slug Typo Fixed Live:** `Hinge Health` used `ashby:hingehealth` (**404**) in `corridor_ecity_west.csv`; actual live board is **`ashby:hinge-health`** (HTTP 200, **76 tot, 4 BLR / 4 BLR eng**).
6. **Existing P0 `hygiene_patches.csv` bugs confirmed:** `YMinds Artificial Intelligence LLP` (`intel` substring bug), `classify_company()` ignoring `CompanyAlias`, and recommended aliases: `'first american' -> 'first american india'`, `'level ai' -> 'levelai'`, `'disney hotstar' -> 'jiostar'`, `'disney (india) private limited' -> 'disney'`, `'rocket india' -> 'rocket companies'`, `'ecl' -> 'efficient capital labs'`, `'technoiogy@ia' -> 'impact analytics'`.

---

## 5. Borderline Cases Requiring User Approval

| Company | Live Evidence | Current CSV Disposition | Question for User |
|---|---|---|---|
| **Commure** (`ashby:commure`) | HTTP 200, 64 tot, **0 Bengaluru**, **8 Gurugram, India** (incl. `Software Engineer (India)`, `Security Engineer`) | `TRACK_DIRECT_ATS`, `weekly`, `healthcare_badge=yes` | Keep on `weekly` watch in case BLR opens post-Augmedix merger, or move to `TRACK_CATALOG_LOW_PRIORITY` (Gurugram-only)? |
| **Augmedix** (`smartrecruiters:Augmedix`) | HTTP 200 branded page, **0/0 postings**; acquired by Commure | `TRACK_CATALOG_LOW_PRIORITY`, `weekly`, `healthcare_badge=yes` | Retire/alias into `commure` or keep separate low-priority watch? |
| **Ontologize** (`ashby:ontologize`) | HTTP 200, 4 tot, 2 BLR: `Technical Instructor — Palantir Foundry & AIP` + `Technical Content & Curriculum Developer` | `TRACK_DIRECT_ATS`, `weekly` | Palantir training/assessment partner — keep or block as consulting/training? |
| **Teragonia** (`workable:teragonia`) | HTTP 200, **0/0 postings** | `TRACK_CATALOG_LOW_PRIORITY`, `weekly` | US PE value-creation AI platform vs consulting ratio — keep or block? |
| **EdgeVerve Systems** | E-City Phase 1, BrassRing portal (`Finacle` banking suite) | `TRACK_XRAY_OR_JSEARCH`, `weekly` | Wholly-owned Infosys **product** subsidiary — keep separate or block with parent Infosys? |
| **Datacor** (`greenhouse:datacor`) | HTTP 200, 9 tot, **0 India/BLR** | `TRACK_DIRECT_ATS`, `weekly` | Verify real BLR engineering team vs registered sales/entity office |
| **Reo.Dev** (`ashby:reo-dev`) | HTTP 200, 9 tot, 9 BLR — **0 eng** (GTM/SDR/Marketing/TAM) | `TRACK_DIRECT_ATS`, `weekly` | Keep weekly to catch next backend opening? |
| **ArisGlobal** (`smartrecruiters:ArisGlobal`) | SR API 200 0/0 & HTML redirects to generic `jobs.smartrecruiters.com` | `TRACK_XRAY_OR_JSEARCH`, `custom_portal`, `weekly` | Pair with `arisglobal.com/careers/`; confirm SR tenant deprecated |
| **ALLEN Digital** (`workable:allen-digital`) | Workable v3 HTTP 200, **0/0 postings** (v1 widget previously 429) | `TRACK_CATALOG_LOW_PRIORITY`, `weekly` | Keep JSearch active; re-probe later |
| **Scapia** (`workable:scapia`) | Workable v3 HTTP 200, **0/0 postings** (prior 429) | `TRACK_CATALOG_LOW_PRIORITY`, `weekly` | Keep custom site/JSearch watch until Workable re-opens |
| **Nielsen Sports** (`hygiene` #608) | Separate `established/gcc` job #608 in DB; `The Nielsen Company` SR has 47 BLR | `TRACK_CATALOG_LOW_PRIORITY`, `weekly` | Keep distinct key or alias to `the nielsen company`? |
| **Level AI** (`ashby:level-ai`) | HTTP 200, 12 tot, **11 IN eng / 4 BLR eng** (separate live board from Five9 GH!) | `TRACK_DIRECT_ATS`, `daily` | Confirm keep separate from baseline `Five9` GH (recommended: yes!) |
| **Indegene** | Public life-sciences commercialization & digital services firm | **`BLOCK_SERVICE`** (both SR slugs NOT linked!) | Confirm permanent `BLOCK_SERVICE` (recommended: yes!) |
| **Tether Operations** (`recruitee:tether`) | HTTP 200, 195 tot, 7 BLR/remote-IN, 4 eng (AI Research, Frontend Desktop) | `TRACK_DIRECT_ATS`, `daily` | Verify crypto/remote-first preference (set `daily` due to 4 BLR/remote-IN eng) |
| **Supa Health** (`ashby:supa`) | HTTP 200, 3 tot, 2 BLR eng (`Product Engineer`, `Staff SWE`) | `TRACK_DIRECT_ATS`, `daily`, `healthcare_badge=yes` | Confirmed distinct from baseline `Supabase` (`ashby:supabase`)! |
| **Motorola Mobility** | Bagmane Tech Park (Lenovo-owned) | `TRACK_XRAY_OR_JSEARCH`, `weekly` | Confirmed distinct from baseline `Motorola Solutions` (Manyata)! |

---

## 6. Cross-Corridor Deduplication & Merge Log

**20 merged groups (20 duplicate rows consolidated):**

| Canonical Key | Count | Merged Sources (source, name, action, channel) |
|---|---:|---|
| `7-eleven` | 2 | `north`: 7-Eleven Global Solution Center (`TRACK_JSEARCH_PROBE`, `jsearch_and_probe:https://7-eleven-gsc.ripplehire.com`); `hygiene`: 7-Eleven Global Solution Center – India (`TRACK_XRAY_OR_JSEARCH`, `jsearch_and_probe:https://careers.7-eleven.com`) |
| `alegeus` | 2 | `whitefield`: Alegeus (`TRACK_WORKDAY_XRAY`, `workday_xray:alegeus.wd1.myworkdayjobs.com/Alegeus_Externa`); `hygiene`: Alegeus (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://www.alegeus.com/careers`) |
| `analytic edge` | 2 | `orr`: Analytic Edge (`BLOCK_SERVICE`, `none:https://analytic-edge.com/careers/`); `ecity_west`: Analytic Edge (C5i) (`BLOCK_SERVICE`, `none:https://www.analytic-edge.com`) |
| `asm technologies` | 2 | `whitefield`: ASM Technologies (`BLOCK_SERVICE`, `blocklist:asmltd.com`); `cbd_egl`: ASM Technologies (`BLOCK_SERVICE`, `block_list:https://www.asmltd.com`) |
| `bt group` | 2 | `orr`: BT Group (`TRACK_XRAY_OR_JSEARCH`, `jsearch_and_probe:https://www.bt.com/careers/en/locations/india`); `hygiene`: BT Group (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://jobs.bt.com`) |
| `carelon` | 2 | `whitefield`: Carelon Global Solutions (Elevance Health) (`TRACK_WORKDAY_XRAY`, `workday_xray:elevancehealth.wd1.myworkdayjobs.com/carelong`); `hygiene`: Carelon Global Solutions India (`TRACK_XRAY_OR_JSEARCH`, `jsearch_and_probe:https://www.carelonglobal.in/careers`) |
| `clanx` | 2 | `startup_south`: ClanX (`BLOCK_SERVICE`, `recruitee:clanx`); `hygiene`: CLANX (`BLOCK_SERVICE`, `none:`) |
| `collins aerospace` | 2 | `north`: Collins Aerospace (RTX) (`TRACK_WORKDAY_XRAY`, `workday_xray:globalhr.wd5.myworkdayjobs.com/REC_RTX_Ext_Ga`); `hygiene`: Collins Aerospace (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://careers.rtx.com`) |
| `dexcom` | 2 | `north`: Dexcom (`TRACK_ENTERPRISE_PORTAL`, `eightfold_pcsx:https://dexcom.eightfold.ai`); `hygiene`: Dexcom (`TRACK_XRAY_OR_JSEARCH`, `jsearch_and_probe:https://careers.dexcom.com`) |
| `disney` | 2 | `orr`: The Walt Disney Company (`TRACK_XRAY_OR_JSEARCH`, `workday_xray:disney.wd5.myworkdayjobs.com/disneycareer`); `hygiene`: Disney (India) Private Limited (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://jobs.disneycareers.com`) |
| `ekinops` | 2 | `orr`: Ekinops (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_and_probe:https://www.ekinops.com/group/careers/`); `ecity_west`: Ekinops (`TRACK_CUSTOM_PORTAL`, `custom:https://www.ekinops.com/careers/`) |
| `esko` | 2 | `north`: Esko-Graphics (Veralto) (`TRACK_WORKDAY_XRAY`, `workday_xray:veralto.wd1.myworkdayjobs.com/EskoJobs`); `hygiene`: Esko (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://www.esko.com/en/company/careers`) |
| `first american` | 2 | `hygiene`: First American (`TRACK_CATALOG_LOW_PRIORITY`, `jsearch_only:https://careers.firstam.com`); `upgrades`: First American India (`VERIFY_LOW_BLR_ENTERPRISE`, `phenom_official:https://careers.firstam.com`) |
| `fm global` | 2 | `north`: FM (formerly FM Global) (`TRACK_JSEARCH_PROBE`, `jsearch_and_probe:https://www.fm.com/careers`); `cbd_egl`: FM (FM Global) (`TRACK_ENTERPRISE_PORTAL`, `icims:https://careers.fm.com`) |
| `indegene` | 2 | `north`: Indegene (`BLOCK_SERVICE`, `smartrecruiters:Indegene`); `startup_south`: Indegene (`BLOCK_SERVICE`, `smartrecruiters:IndegeneLimited`) |
| `levelai` | 2 | `startup_south`: Level AI (`TRACK_DIRECT_ATS`, `ashby:level-ai`); `hygiene`: Level AI (`TRACK_XRAY_OR_JSEARCH`, `jsearch_and_probe:https://thelevel.ai/careers`) |
| `microland` | 2 | `orr`: Microland (`BLOCK_SERVICE`, `none:https://careers.microland.com/`); `ecity_west`: Microland (`BLOCK_SERVICE`, `none:https://www.microland.com`) |
| `optiv` | 2 | `north`: Optiv (`TRACK_WORKDAY_XRAY`, `workday_xray:optiv.wd5.myworkdayjobs.com/Optiv_Careers`); `cbd_egl`: Optiv Security (`ADD_WORKDAY_XRAY`, `workday_xray:optiv.wd5.myworkdayjobs.com/Optiv_Careers`) |
| `saviynt` | 2 | `orr`: Saviynt (`TRACK_DIRECT_ATS`, `lever:saviynt`); `ecity_west`: Saviynt (`TRACK_CUSTOM_PORTAL`, `custom:https://saviynt.com/company/careers/`) |
| `scapia` | 2 | `orr`: Scapia (`TRACK_DIRECT_ATS`, `workable:scapia`); `startup_south`: Scapia (`WATCH_CUSTOM`, `custom:https://www.scapia.cards/`) |

*Also explicitly checked and kept **SEPARATE**:* `Rocket Software` vs `Rocket Companies (Rocket India)`; `The Nielsen Company` vs `NielsenIQ (NIQ)` vs `Nielsen Sports`; `Supa Health` vs `Supabase`; `Motorola Mobility` vs `Motorola Solutions`; `Level AI` vs `Five9`; `Recro` vs `Recrosoft` (siblings, keep both block tokens); `Allegion` vs `Legion Technologies`; `Genera` vs `Societe Generale`.

---

## 7. X-Ray Fixes, Upgrades & Acquisition Remaps (`portal_upgrades.csv`)

| Company | Action | Channel | Target | Live / Note |
|---|---|---|---|---|
| **Intuitive Surgical** | `TRACK_DIRECT_ATS` | `smartrecruiters` | `intuitive` | UPGRADE from JSearch-only (no watchlist row). Live HTTP 200 JSON; org='Intuitive' (da Vinci SP surgical robotics); is_slug_plausible=True; 24 BLR / 840 total (i |
| **American Express** | `TRACK_ENTERPRISE_ORACLE` | `oracle_cloud` | `egug.fa.us2.oraclecloud.com&#124;CX_1` | UPGRADE from JSearch-only (no watchlist/EP). Live HTTP 200 Oracle Recruiting Cloud JSON (siteNumber=CX_1, linked from americanexpress.com/en-us/careers/); 10 In |
| **AstraZeneca** | `TRACK_ENTERPRISE_EIGHTFOLD` | `eightfold_pcsx` | `https://astrazeneca.eightfold.ai&#124;astrazeneca.com` | UPGRADE from watchlist workday:astrazeneca (no EP). Live HTTP 200 Eightfold PCSX JSON (linked from careers.astrazeneca.com); 5 BLR / 21 India total (1 BLR for q |
| **Takeda** | `TRACK_ENTERPRISE_SITEMAP_JSONLD` | `sitemap_jsonld` | `https://jobs.takeda.com/sitemap.xml` | UPGRADE from watchlist workday:takeda (no EP). Live HTTP 200 XML (3,508 URLs, 32 /job/bengaluru/ URLs, 7 tech/data-like); verified schema.org JobPosting JSON-LD |
| **Hasura (PromptQL)** | `NEW_ADAPTER_CANDIDATE` | `gem` | `https://api.gem.com/job_board/v0/promptql/job_posts/` | hasura.io/careers redirects to promptql.io/careers (rebrand). Public unauthenticated Gem JSON HTTP 200: 2 India/BLR of 5 total ('Forward Deployed Analyst, Banga |
| **First American India** | `VERIFY_LOW_BLR_ENTERPRISE` | `phenom_official` | `https://careers.firstam.com` | Live HTTP 200 Phenom JSON (181 global, 52 software), currently 0 India/BLR hits. Also discovered Workday X-Ray host firstam.wd1.myworkdayjobs.com/firstamericanc |
| **ALLEN Digital** | `VERIFY_EMPTY_DIRECT_ATS` | `workable` | `allen-digital` | apply.workable.com/allen-digital/ HTTP 200 ('ALLEN Digital - Current Openings'), but Workable v3 API returned total=0 (widget v1 returned 429). Re-probe later;  |
| **BrowserStack** | `REGISTER_WORKDAY_XRAY` | `workday_xray` | `browserstack.wd3.myworkdayjobs.com/External` | Discovered directly in browserstack.com/careers HTML. Register in workday_xray_hosts (disabled X-Ray only; never poll Workday directly). |
| **Zebra Technologies** | `UPDATE_WORKDAY_XRAY_HOST` | `workday_xray` | `zebra.wd501.myworkdayjobs.com/Zebra_careers` | CORRECTION: zebra.com HTML links zebra.wd501.myworkdayjobs.com/Zebra_careers (watchlist & xray_hosts have stale wd3 host zebra.wd3.myworkdayjobs.com/zebra!). |
| **McKesson** | `REGISTER_WORKDAY_XRAY` | `workday_xray` | `mckesson.wd3.myworkdayjobs.com/External_Careers` | Replaces trapped smartrecruiters:mckesson4. Also checked careers.mckesson.com/sitemap.xml (TalentBrew JSON-LD=True): 0 true BLR URLs ('india' matched indianapol |
| **Bank of America** | `REGISTER_WORKDAY_XRAY` | `workday_xray` | `ghr.wd1.myworkdayjobs.com/lateral-us` | Discovered in careers.bankofamerica.com HTML (also references bac.avature.net). Register Workday X-Ray host only. |
| **Walmart** | `UPDATE_WORKDAY_XRAY_HOST` | `workday_xray` | `walmart.wd504.myworkdayjobs.com` | New wd504 shard observed via search alongside existing walmart.wd5.myworkdayjobs.com in workday_xray_hosts. Rejected fake bamboohr:walmart. |
| **Target** | `CONFIRM_WORKDAY_XRAY_SITE` | `workday_xray` | `target.wd5.myworkdayjobs.com/targetcareers` | Confirmed site path /targetcareers in corporate.target.com/careers HTML (host already in workday_xray_hosts). |
| **Sprinklr** | `CONFIRM_WORKDAY_XRAY_SITE` | `workday_xray` | `sprinklr.wd1.myworkdayjobs.com/careers` | Confirmed site path /careers in sprinklr.com/careers/ HTML; no hidden Phenom/Eightfold found. Keep Workday X-Ray. |
| **Solventum** | `CONFIRM_WORKDAY_XRAY_SITE` | `workday_xray` | `healthcare.wd1.myworkdayjobs.com/Search` | Confirmed site path /Search via Workday search (3M spinoff). careers.solventum.com NXDOMAIN; no Phenom/Eightfold. |
| **Genesys** | `KEEP_WORKDAY_XRAY` | `workday_xray` | `genesys.wd1.myworkdayjobs.com/Genesys` | careers.genesys.com NXDOMAIN; www.genesys.com/company/careers has no Phenom/Eightfold/JSON-LD. Keep Workday X-Ray. |
| **Altair Engineering** | `REMAP_ACQUIRED_PORTAL` | `custom_portal` | `https://jobs.sw.siemens.com/` | ACQUIRED BY SIEMENS: altair.com/careers 301-redirects to jobs.sw.siemens.com (Siemens Digital Industries Software). Replaces trapped smartrecruiters:AltairEngin |
| **Salesforce** | `KEEP_WORKDAY_XRAY` | `workday_xray` | `salesforce.wd12.myworkdayjobs.com` | Already in workday_xray_hosts. salesforce.com/company/careers exposes no Phenom/Eightfold. Rejected fake bamboohr:salesforce! |
| **Carl Zeiss** | `KEEP_WORKDAY_XRAY` | `workday_xray` | `zeissgroup.wd3.myworkdayjobs.com` | Already in workday_xray_hosts. Rejected dummy lever:zeiss (3 SF roles incl. '323232'). |

---

## 8. Excluded, Trap-Rejected & Baseline-Covered Logs

### 8A. Enforced Trap Guards & Caught False Positives (ZERO emitted as Direct ATS / Portal)
`ashby:scaler`, `ashby:velocity`, `ashby:even`, `ashby:emagine`, `smartrecruiters:PentozTechnology`, `smartrecruiters:AltairEngineeringInc`, `smartrecruiters:mckesson4`, `tevapharm.eightfold.ai`, `careers.se.com`, `breezy:google`, `bamboohr:zepto`, `bamboohr:salesforce`, `bamboohr:walmart`, `lever:zeiss`, `smartrecruiters:symphonyai`, `lever:epifi`, `lever:payugpo`, plus `smartrecruiters:Indegene` / `smartrecruiters:IndegeneLimited` (Indegene is `BLOCK_SERVICE`).

### 8B. Excluded Rows (4)
- `ecity_west` · **Anthem Biosciences** (`anthem biosciences`): SKIP_WETLAB_HEAVY (wet-lab/CDMO plant, minimal SWE II relevance)
- `ecity_west` · **Aragen Life Sciences** (`aragen life sciences`): SKIP_WETLAB_HEAVY (wet-lab/CDMO plant, minimal SWE II relevance)
- `ecity_west` · **Stelis Biopharma (OneSource)** (`stelis biopharma`): SKIP_WETLAB_HEAVY (wet-lab/CDMO plant, minimal SWE II relevance)
- `upgrades` · **PayU** (`payu`): SKIP_NON_BLR_ATS (lever:payugpo — 0 BLR / 12 Poland-Romania roles; PayU already in baseline catalog)

### 8C. Cleanly Baseline-Covered Rows Dropped from CSV (70)
- `upgrades` · **Optum** (`optum`, `sitemap_jsonld:https://careers.unitedhealthgroup.com/sitemap.xml`): ALREADY_ACTIVE_ENTERPRISE (already live in baseline)
- `upgrades` · **Redis** (`redis`, `ashby:redis`): ALREADY_ACTIVE_DIRECT_ATS (already live in baseline)
- `upgrades` · **Cockroach Labs** (`cockroach labs`, `greenhouse:cockroachlabs`): ALREADY_ACTIVE_DIRECT_ATS (already live in baseline)
- `upgrades` · **PostHog** (`posthog`, `ashby:posthog`): ALREADY_ACTIVE_DIRECT_ATS (already live in baseline)
- `upgrades` · **Target** (`target`, `workday_xray:target.wd5.myworkdayjobs.com/targetcareers`): Cleanly covered in baseline catalog (CONFIRM_WORKDAY_XRAY_SITE)
- `upgrades` · **Sprinklr** (`sprinklr`, `workday_xray:sprinklr.wd1.myworkdayjobs.com/careers`): Cleanly covered in baseline catalog (CONFIRM_WORKDAY_XRAY_SITE)
- `upgrades` · **Solventum** (`solventum`, `workday_xray:healthcare.wd1.myworkdayjobs.com/Search`): Cleanly covered in baseline catalog (CONFIRM_WORKDAY_XRAY_SITE)
- `upgrades` · **Genesys** (`genesys`, `workday_xray:genesys.wd1.myworkdayjobs.com/Genesys`): Cleanly covered in baseline catalog (KEEP_WORKDAY_XRAY)
- `upgrades` · **Altair Engineering** (`altair engineering`, `custom_portal:https://jobs.sw.siemens.com/`): Cleanly covered in baseline catalog (REMAP_ACQUIRED_PORTAL)
- `upgrades` · **Cashfree** (`cashfree`, `kula:https://careers.kula.ai/cashfree`): Cleanly covered in baseline catalog (KEEP_JSEARCH_KULA)
- `upgrades` · **Plum** (`plum`, `kula:https://careers.kula.ai/plumhq`): Cleanly covered in baseline catalog (KEEP_JSEARCH_KULA)
- `upgrades` · **CleverTap** (`clevertap`, `kula:https://careers.kula.ai/clevertap`): Cleanly covered in baseline catalog (KEEP_JSEARCH_KULA)
- `upgrades` · **Ultrahuman** (`ultrahuman`, `zohorecruit:https://ultrahuman.zohorecruit.in/jobs/Careers`): Cleanly covered in baseline catalog (KEEP_JSEARCH_ZOHO)
- `upgrades` · **HealthPlix** (`healthplix`, `zohorecruit:https://recruit.healthplix.com/jobs/Careers`): Cleanly covered in baseline catalog (KEEP_JSEARCH_ZOHO)
- `upgrades` · **Yellow.ai** (`yellow.ai`, `zohorecruit:https://careers.yellow.ai/jobs/Careers`): Cleanly covered in baseline catalog (KEEP_JSEARCH_ZOHO)
- `upgrades` · **Flipkart** (`flipkart`, `turbohire:https://flipkart.turbohire.co`): Cleanly covered in baseline catalog (KEEP_JSEARCH_TURBOHIRE)
- `upgrades` · **Setu** (`setu`, `turbohire:https://pinelabsgroup.turbohire.co`): Cleanly covered in baseline catalog (KEEP_JSEARCH_TURBOHIRE)
- `upgrades` · **Pine Labs** (`pine labs`, `turbohire:https://pinelabsgroup.turbohire.co`): Cleanly covered in baseline catalog (KEEP_JSEARCH_TURBOHIRE)
- `upgrades` · **Rapido** (`rapido`, `darwinbox:https://rapido.darwinbox.in/ms/candidate`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **Darwinbox** (`darwinbox`, `darwinbox:https://dbx.darwinbox.in/ms/candidate`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **Perfios** (`perfios`, `darwinbox:https://perfios.darwinbox.in/ms/candidate`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **Moneyview** (`moneyview`, `darwinbox:https://moneyview.darwinbox.in/ms/candidate`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **Docon** (`docon`, `darwinbox:https://myhr.darwinbox.in/ms/candidate`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **CarDekho** (`cardekho`, `darwinbox:https://careers.cardekho.com/`): Cleanly covered in baseline catalog (KEEP_JSEARCH_DARWINBOX)
- `upgrades` · **Open Financial** (`open financial`, `keka:https://open.money/company/careers`): Cleanly covered in baseline catalog (KEEP_JSEARCH_KEKA)
- `upgrades` · **CoinSwitch** (`coinswitch`, `recruiterflow:https://coinswitch.co/careers`): Cleanly covered in baseline catalog (KEEP_JSEARCH_RECRUITERFLOW)
- `upgrades` · **Juspay** (`juspay`, `custom_portal:https://joinus.juspay.in`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Zepto** (`zepto`, `custom_portal:https://www.zepto.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Goldman Sachs** (`goldman sachs`, `oracle_or_custom:https://higher.gs.com/results`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Salesforce** (`salesforce`, `workday_xray:salesforce.wd12.myworkdayjobs.com`): Cleanly covered in baseline catalog (KEEP_WORKDAY_XRAY)
- `upgrades` · **Swiss Re** (`swiss re`, `successfactors:https://careers.swissre.com`): Cleanly covered in baseline catalog (KEEP_SUCCESSFACTORS_JSEARCH)
- `upgrades` · **ExxonMobil** (`exxonmobil`, `successfactors:https://jobs.exxonmobil.com`): Cleanly covered in baseline catalog (KEEP_SUCCESSFACTORS_JSEARCH)
- `upgrades` · **JLR** (`jlr`, `successfactors:https://www.jaguarlandrovercareers.com`): Cleanly covered in baseline catalog (KEEP_SUCCESSFACTORS_JSEARCH)
- `upgrades` · **Societe Generale** (`societe generale`, `taleo:https://careers.societegenerale.com`): Cleanly covered in baseline catalog (KEEP_TALEO_JSEARCH)
- `upgrades` · **Best Buy** (`best buy`, `brassring:https://jobs.bestbuy.com`): Cleanly covered in baseline catalog (KEEP_BRASSRING_JSEARCH)
- `upgrades` · **Teva** (`teva`, `custom_portal:https://www.tevapharm.com/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Fi Money** (`fi money`, `custom_portal:https://fi.money/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Even Healthcare** (`even healthcare`, `custom_portal:https://even.in/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Carl Zeiss** (`carl zeiss`, `workday_xray:zeissgroup.wd3.myworkdayjobs.com`): Cleanly covered in baseline catalog (KEEP_WORKDAY_XRAY)
- `upgrades` · **Chargebee** (`chargebee`, `custom_portal:https://www.chargebee.com/company/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Urban Company** (`urban company`, `custom_portal:https://careers.urbancompany.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Orange Health** (`orange health`, `custom_portal:https://join.com/companies/orangehealth`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Tata 1mg** (`tata 1mg`, `custom_portal:https://www.1mg.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Innovaccer** (`innovaccer`, `custom_portal:https://innovaccer.ai/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Amagi** (`amagi`, `custom_portal:https://www.amagi.com/careers/open-roles`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **BharatPe** (`bharatpe`, `custom_portal:https://bharatpe.com/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Zerodha** (`zerodha`, `custom_portal:https://careers.zerodha.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Udaan** (`udaan`, `custom_portal:https://udaan.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **KreditBee** (`kreditbee`, `custom_portal:https://www.kreditbee.in/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Rupeek** (`rupeek`, `custom_portal:https://rupeek.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Stable Money** (`stable money`, `custom_portal:https://stablemoney.in/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Gojek** (`gojek`, `custom_portal:https://www.gotocompany.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Tally Solutions** (`tally`, `custom_portal:https://tallysolutions.com/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Oolka** (`oolka`, `custom_portal:https://www.oolka.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Finnable** (`finnable`, `custom_portal:https://www.finnable.com/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **D. E. Shaw** (`d e shaw`, `custom_portal:https://www.deshawindia.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Revolut** (`revolut`, `custom_portal:https://www.revolut.com/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **HSBC** (`hsbc`, `custom_portal:https://www.hsbc.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Caterpillar** (`caterpillar`, `custom_portal:https://careers.caterpillar.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **5C Network** (`5c network`, `custom_portal:https://www.5cnetwork.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Medi Assist** (`medi assist`, `custom_portal:https://www.mediassist.in/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Myntra** (`myntra`, `custom_portal:https://careers.myntra.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **MakeMyTrip** (`makemytrip`, `custom_portal:https://careers.makemytrip.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Dream11** (`dream11`, `custom_portal:https://www.dreamsports.group/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Uber** (`uber`, `custom_portal:https://jobs.uber.com/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Google** (`google`, `custom_portal:https://careers.google.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Nutanix** (`nutanix`, `custom_portal:https://careers.nutanix.com`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **Netcore Unbxd** (`netcore unbxd`, `custom_portal:https://netcore.ai/careers/`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **SymphonyAI** (`symphonyai`, `custom_portal:https://www.symphonyai.com/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)
- `upgrades` · **IDrive** (`idrive`, `custom_portal:https://www.idriveonlinebackup.com/india/careers`): Cleanly covered in baseline catalog (KEEP_CUSTOM_JSEARCH)

### 8D. Tier Conflicts (0)
Zero cross-CSV or baseline tier conflicts detected.

### 8E. `import_blr_corridor_csv.py --dry-run` Validation
- `rows_total`: `328`, `conflicts`: **`0`**, `inserted`: `608`, `updated`: `1`, `skipped_existing`: `30`, `profile_blocked_added`: `72`, `xray_hosts_registered`: `47`, `xray_batches_added`: `10`, `seed_added`: `598`, `watchlisted_skipped`: `52` (expected without `--verify-live`).
