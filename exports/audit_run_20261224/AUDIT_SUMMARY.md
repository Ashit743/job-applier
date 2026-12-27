# Bengaluru Multi-Agent Company Discovery, Portal Upgrade & DB Hygiene Audit (`audit_20261224`)

> **Operating Mode:** `AUTO_APPLY = false` (strictly read-only — **0 mutations** to `backend/data/job_applier.db`, `backend/app/data/company_catalog_seed.json`, `backend/app/`, or `frontend/`).
> **DB Backup:** `backend/data/backups/job_applier_20261224_045310.db`
> **Staging Directory:** `exports/audit_run_20261224/`
> **Merged CSV (ready for approval):** `exports/audit_run_20261224/blr_companies_audit_next.csv` (`328` unique rows, exact 15-column schema, `conflicts: 0`)

---

## 1. Executive Summary

| Stage / Agent | Output File | Raw Rows | Key Highlights |
|---|---|---:|---|
| Phase 0 Snapshot | `baseline_snapshot.json` | 304 active job groups | `gcc: 218`, `established_product: 421`, `service_hint: 442`, `healthcare: 77`, `watchlist: 184`, `enterprise_portals: 36`, `workday_xray_hosts: 65`, `jsearch_queries: 61` |
| `corridor_orr` | `corridor_orr.csv` | 40 | `lever:saviynt`, `lever:cambiumnetworks`, `ashby:reo-dev`, 12 Workday X-Ray, 7 blocked |
| `corridor_whitefield` | `corridor_whitefield.csv` | 41 | `The Nielsen Company` / `NielsenIQ`, `BradyCorporation`, `Netradyne`, 16 Workday X-Ray, 8 blocked |
| `corridor_north` | `corridor_north.csv` | 45 | `greenhouse:blend`, `dexcom.eightfold.ai`, `eaton.eightfold.ai`, 11 Workday X-Ray, 11 blocked |
| `corridor_startup_south` | `corridor_startup_south.csv` | 48 | 34 live-probed Direct ATS (`Supa Health`, `Meraki Labs`, `Emergent Labs`, `Ema`, `Enterpret`, `Cyberhaven`, `Abnormal AI`, `SigNoz`, etc.), 9 blocked |
| `corridor_cbd_egl` | `corridor_cbd_egl.csv` | 40 | `ashby:uipath`, `greenhouse:mitsogoinc`, Oracle Cloud `Pearson` & `Tejas Networks`, 8 blocked |
| `corridor_ecity_west` | `corridor_ecity_west.csv` | 45 | 20 healthcare rows (`Definitive Healthcare India`, `Hinge Health`, `SAIGroup`, `ConcertAI`), 7 blocked |
| `db_leak_and_hygiene_auditor` | `hygiene_patches.csv` + `db_hygiene_audit.md` | 79 | 27 net-new `BLOCK_SERVICE` leaks (incl. `YMinds` inside `gcc`), 52 promotions (`14 gcc`, `38 product`), 2 P0 classifier bugs, 28 aliases, 89 `daily→weekly` demotions |
| `portal_upgrade_prober` | `portal_upgrades.csv` + `portal_upgrades.md` | 83 | 4 ready-today upgrades (`Intuitive`, `AmEx`, `AstraZeneca`, `Takeda`), `Hasura/PromptQL` Gem candidate, 6 Workday X-Ray fixes/additions, `Altair → Siemens` |
| **`ats_live_verifier` (Merged)** | **`blr_companies_audit_next.csv` + `verification_table.md`** | **328** | **421 raw − 20 deduped − 4 excluded − 70 baseline + 1 split (`Nielsen`) = 328 unique rows (`conflicts: 0`)** |

### Merged `blr_companies_audit_next.csv` Breakdown

| Action Bucket | Rows | Breakdown |
|---|---:|---|
| `TRACK_DIRECT_ATS` | **52** | `ashby`: 27 · `greenhouse`: 14 · `smartrecruiters`: 6 · `lever`: 2 · `workable`: 2 · `recruitee`: 1 |
| `TRACK_ENTERPRISE_PORTAL` | **7** | `oracle_cloud`: 3 · `eightfold_pcsx`: 3 · `sitemap_jsonld`: 1 |
| `TRACK_XRAY_OR_JSEARCH` | **145** | `jsearch_and_probe`: 56 · `workday_xray`: 48 · `workday`: 4 · `jsearch_or_custom`: 7 · `custom`/`custom_portal`: 10 · `successfactors`: 3 · `enterprise_portal`: 3 · `gem`: 2 · 1 each (`icims`, `darwinbox_or_jsearch`, `oracle_cloud`, `jobvite`, `polymer`, `brassring`, `bamboohr`, `taleo`, `careerpuck`, `kula`, `jazzhr`, `avature`) |
| `TRACK_CATALOG_LOW_PRIORITY` | **52** | Real product/GCC firms + verified empty boards kept out of `early_or_unverified` |
| `BLOCK_SERVICE` | **72** | IT services, consulting, Big 4, ER&D, staffing, EOR, BPO, executive search (incl. 27 live DB leaks!) |
| **Total** | **328** | **`gcc`: 102 · `established_product`: 154 · `service`: 72 · `healthcare_badge=yes`: 46** |

---

## 2. Live Verification Highlights (Full Table in `verification_table.md`)

- **74 live probes evaluated by `ats_live_verifier`:** `verified_daily`: **39** (`35` Direct ATS + `4` Enterprise) · `verified_weekly`: **20** (`17` Direct ATS + `3` Enterprise) · `demoted`: **13** · `rejected_collision`: **0** *(caught `NielsenIQ → TheNielsenCompany` mismatch and split both boards cleanly!)* · `new_adapter_candidate`: **2** (`gem`: `Hasura/PromptQL`, `SoundHound AI`).

### Ready-Today Enterprise Portal Upgrades (7 — register manually in `enterprise_sync.py`)
| Company | Channel | Target | HTTP | BLR / Total | Cadence |
|---|---|---|---:|---:|---|
| **American Express** | `oracle_cloud` | `egug.fa.us2.oraclecloud.com\|CX_1` | 200 | 2 eng / 3 / 10 IN SW | `daily` |
| **Dexcom** | `eightfold_pcsx` | `dexcom.eightfold.ai\|dexcom.com` | 200 | 4 eng / 10 / 23 p1 | `daily` |
| **Pearson** | `oracle_cloud` | `hccz.fa.em3.oraclecloud.com\|CX_1` | 200 | 19 eng / 26 / 34 IN SW | `daily` |
| **Tejas Networks** | `oracle_cloud` | `iablcp.fa.ocs.oraclecloud.com\|TejasNetworks` | 200 | 7 eng / 20 / 21 IN SW | `daily` |
| **AstraZeneca** | `eightfold_pcsx` | `astrazeneca.eightfold.ai\|astrazeneca.com` | 200 | 5 BLR (empty q) / 21 IN | `weekly` |
| **Eaton** | `eightfold_pcsx` | `eaton.eightfold.ai\|eaton.com` | 200 | 1 eng / 1 | `weekly` |
| **Takeda** | `sitemap_jsonld` | `jobs.takeda.com/sitemap.xml` | 200 | 13 tech / 41 BLR / 3,508 | `weekly` |

### Top Verified Direct ATS Additions (`daily`: 35 | `weekly`: 17)
- **Standout `daily` boards (HTTP 200, `plausible=True`, Node/TS/Python/Healthcare/Tier-1+2):**
  `Supa Health` (`ashby:supa`, 2/2/3, healthcare, distinct from Supabase), `Hinge Health` (`ashby:hinge-health`, fixed from 404 typo, 4/4/76, healthcare), `Intuitive Surgical` (`sr:intuitive`, upgrade from JSearch, 2/24/840, healthcare), `Definitive Healthcare India` (`gh:definitivehcindia`, 1/7/7, healthcare), `SAIGroup / TeraRecon` (`gh:saigroup`, 5/9/10, healthcare), `Meraki Labs / Nurix AI` (`ashby:meraki-labs`, 6/16/20), `Emergent Labs` (`gh:emergentlabsinc`, 8/20/22), `Ema` (`ashby:ema`, 8/12/38), `Enterpret` (`gh:enterpret`, 5/8/16), `Cyberhaven` (`ashby:cyberhaven`, 8/8/28), `Abnormal AI` (`ashby:abnormal.ai`, 6/7/76), `Collinear AI` (`ashby:collinear-ai`, 5/5/19), `Legion Technologies` (`gh:legion`, 4/10/22), `Level AI` (`ashby:level-ai`, 4/4/12, 11 IN eng), `Saviynt` (`lever:saviynt`, 3/14/61), `The Nielsen Company` (`sr:TheNielsenCompany`, 10+/47/135), `KoiReader Technologies` (`sr:KoiReaderTechnologies`, 7/8/8), `Tether Operations` (`recruitee:tether`, 4/7/195), `SigNoz` (`ashby:signoz`, 3 IN-remote SWE), `UiPath` (`ashby:uipath`, 1/7/101), `Fortanix` (`workable:fortanix`, 1/2/17), `PriceLabs` (`workable:pricelabs`, 2 IN-remote SRE), `Cambium Networks` (`lever:cambiumnetworks`, 1/2/3), `CrashPlan`, `Prodigal`, `Instead`, `Granica`, `Genera`, `Korza.ai`, `Broccoli AI`, `Lyzr`, `Merge Money`, `Pravah`, `Ripple Street`, `WisdomAI`.
- **`weekly` boards (17):** `Blend Labs`, `Brady Corporation` (0/0), `Clueso`, `Commure` (Gurugram only — borderline), `ConcertAI`, `Cyware`, `Datacor`, `DevRev`, `Fleek`, `Giga`, `Human Archive`, `Mitsogo (Hexnode)` (Chennai), `Netradyne` (0/0), `NielsenIQ (NIQ)` (0 BLR / 73 IN), `Ontologize` (borderline), `Reo.Dev` (GTM only), `Sieve`.
- **Demoted (13):** `Ivanti`, `DexCare`, `Soulside AI`, `Caxton Associates` (HTTP 404); `ArisGlobal` (SR redirect); `Scapia`, `ALLEN Digital`, `Augmedix`, `Teragonia` (0/0 empty); `Lumen Technologies` (Phenom 405); `DP World` (NXDOMAIN); `Convergint` (no Oracle host); `First American India` (0 IN global; new `firstam.wd1` X-Ray registered).

---

## 3. DB Hygiene, P0 Code Bugs & Cadence Savings

- **27 live `BLOCK_SERVICE` leaks caught** (incl. **`YMinds Artificial Intelligence LLP` #718 inside `gcc`**, `CLANX` 10 jobs + Indeed digest mis-attribution bug, `Flexiple`, `Versatile Club EOR`, `Rempact`, `Aivar Innovations`, `Indegene`, etc.).
- **52 real GCC/Product companies promoted** from `early_or_unverified` (incl. `JPMorgan Chase` fixing **applied job #597**, `Carelon`, `Dexcom`, `7-Eleven GSC`, `Snabbit`, `Impact Analytics`, `Pismo`, `Q2ebanking`, `Locus`, `Alegeus`, `Triomics`).
- **89 of 146 `daily` watchlisted boards → `weekly`** recommended (cuts daily ATS polling by **61%**, 146 → 57).
- **Active portal degradation:** `Microsoft` (`eightfold_pcsx`) currently hitting `HTTP 429` cooldown (17/25 non-ok runs); recommend pacing/weekly demotion. `Aspora` (`id=172`, `ashby:Aspora`) returned `0` across 3 runs (verify slug casing).
- **3 P0 code bugs to fix BEFORE `--apply`:**
  1. `classifier.py:141,146` uses raw substring `_contains_phrase` for `gcc`/`established_product` (`intel` → `YMinds`, `scaler` → `Zscaler`), and `classify_company()` skips `canonicalize_company_name()` (ignoring all `CompanyAlias` rows!).
  2. `canonicalize_company_name()` strips both `Rocket Software` & `Rocket India` to `"rocket"`, strips `BT Group`/`FM Global`/`ASM Technologies`/`TMF Group`/`Rarr Technologies`/`IGT Solutions`/`HID Global`/`o9 Solutions` to 2–4 char tokens, and leaves trailing `&` on `"accord software &"`.
  3. `import_blr_corridor_csv.py` lacks `lever`/`workable`/`recruitee` probes in `probe_direct_ats()` (skipped 5 live-verified boards) **and** fails to strip `|domain` from `eightfold_pcsx` `slug_or_url` during `--verify-live` (caused `getaddrinfo failed` on `dexcom.eightfold.ai|dexcom.com`).
- **X-Ray fixes & acquisition remaps (disabled X-Ray only):** `Zebra Technologies` (`wd501` replaces stale `wd3`), `Walmart` (`wd504` shard added), `BrowserStack` (`wd3`), `McKesson` (`wd3` replaces trap `sr:mckesson4`), `Bank of America` (`ghr.wd1`), `First American India` (`firstam.wd1`), `Altair Engineering` (301 → `jobs.sw.siemens.com`).
- **All 17 trap/false-positive slugs blocked:** `ashby:scaler`, `ashby:velocity`, `ashby:even`, `ashby:emagine`, `sr:PentozTechnology`, `sr:AltairEngineeringInc`, `sr:mckesson4`, `sr:symphonyai`, `sr:Indegene`, `sr:IndegeneLimited`, `tevapharm.eightfold.ai`, `careers.se.com`, `breezy:google`, `bamboohr:zepto`, `bamboohr:salesforce`, `bamboohr:walmart`, `lever:zeiss`, `lever:epifi`, `lever:payugpo`.

---

## 4. `import_blr_corridor_csv.py --dry-run --verify-live` Output

- Command exited **`0`** in `32s` (read-only):
  - `rows_total`: **`328`**
  - `conflicts`: **`0`**
  - `inserted`: **`653`** · `updated`: **`1`** · `skipped_existing`: **`30`** · `seed_added`: **`598`**
  - `profile_blocked_added`: **`72`**
  - `watchlisted_added`: **`45`** (`14` greenhouse, `27` ashby, `4` non-empty smartrecruiters)
  - `watchlisted_skipped`: **`7`** (`5` unsupported `lever`/`workable`/`recruitee` + `2` empty SR `BradyCorporation`/`Netradyne`)
  - `xray_batches_added`: **`10`** · `xray_hosts_registered`: **`47`**
  - Eightfold `--verify-live` in importer hit `getaddrinfo failed` due to `|domain` suffix bug noted above (already verified `HTTP 200` by `ats_live_verifier`).

---

## 5. Decisions Needed Before Running `--apply`

1. **Approve `--apply` on `blr_companies_audit_next.csv`** (plus applying the 3 P0 fixes above to `classifier.py`, `company_intel.py`, and `import_blr_corridor_csv.py`, wiring the 7 verified Enterprise Portals into `enterprise_sync.py`, inserting the 28 recommended `CompanyAlias` pairs, and optionally demoting the 89 low-yield `daily → weekly` boards + `Microsoft` pacing)?
2. **Borderline company calls (default recommendations shown):**
   - `Commure` (`ashby:commure`, Gurugram-only) → keep `weekly` or move to low-priority catalog?
   - `Augmedix` (0 jobs, acq. by Commure) → retire/alias to `commure` or keep separate?
   - `Ontologize` (Palantir instructor/curriculum) → keep `weekly` or `BLOCK_SERVICE`?
   - `Teragonia` (0 jobs, PE AI/consulting hybrid) → keep low-priority or `BLOCK_SERVICE`?
   - `EdgeVerve Systems` (Infosys Finacle product subsidiary) → keep separate or block with Infosys?
   - `Indegene` → confirm permanent `BLOCK_SERVICE` (recommended: **yes**)?
   - `Tether Operations` (`recruitee:tether`, crypto/remote-IN) → keep `daily` or skip/weekly?
   - `Level AI` (`ashby:level-ai`) → keep separate from baseline `Five9` GH (recommended: **yes**)?
3. **Optional new adapter:** Build a lightweight **`gem`** ATS adapter (`Hasura/PromptQL` 2 BLR / 0 SWE currently, `SoundHound AI` 0 IN) or defer?
