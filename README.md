# What hospitals really get paid in Texas

**Live site:** https://aayush-bhusari.github.io/price-transparency-platform/

Since 2022, a federal rule requires most US health insurers and group health plans to publish the prices they have negotiated with every doctor and hospital. The files are public, but they are huge and nearly unreadable. This project takes the files for **Blue Cross Blue Shield of Texas**, the state's largest insurer, turns them into plain numbers for 74 common procedures, and asks one question: **does the same procedure cost the same everywhere?** It doesn't, by a lot.

## What I found

- **The same scan, very different prices.** In Dallas on Blue Choice PPO, the typical hospital price for an abdominal CT scan is **$3,412**. The low end is **$750** and the high end is **$6,561**: nearly 9 times apart for the same scan under the same plan.
- **Hospitals get paid far more than standalone centers for the same service.** Statewide on Blue Choice PPO:

| Procedure | Typical hospital price | Typical cheaper-setting price | Times more |
|---|---|---|---|
| X-ray of lower back | $433 | $36 (imaging center) | 12.1x |
| Abdominal CT scan | $1,764 | $261 (imaging center) | 6.8x |
| MRI of brain | $1,898 | $446 (imaging center) | 4.3x |
| Colonoscopy | $1,964 | $877 (surgery center) | 2.2x |

Gaps are statewide medians, so they run larger than same-county studies (about 55% for colonoscopy). For the same abdominal CT, 87% of imaging centers are paid less than Medicare's national rate.

- **A higher price does not reliably buy higher quality.** I matched 87 hospitals to their Medicare star ratings. Higher-rated hospitals are somewhat more expensive on average, but the link is weak, and within the same city it is close to zero. 9 of the 45 top-rated hospitals are paid **below** the typical price.

## Your questions, answered simply

**Isn't it obvious that a clinic is cheaper than a hospital?**
Partly. The bigger finding is the gap **between hospitals**: the same CT scan in the same city on the same plan ranges from $750 to $6,561. That is not explained by hospital vs. clinic.

**Does cheaper mean worse care?**
Not in this data. Expensive hospitals are only slightly more likely to be highly rated, and within a single city the price says almost nothing about the rating. Three 5-star hospitals are among the cheaper ones.

**Is this legal? Why is it public?**
Yes. Prices are negotiated privately between insurers and providers, and large hospital systems have more bargaining power. The federal Transparency in Coverage rule (2022) forced insurers to publish these prices so patients, employers and researchers can compare them. The files exist; almost nobody can read them. This project closes that gap.

**Are patients being scammed?**
These are the amounts the **insurer** pays, not your out-of-pocket bill. They still matter to you: your deductible and coinsurance are calculated from them, and higher prices push up everyone's premiums.

**What can a patient do with this?**
For a planned, non-emergency procedure (an MRI, a colonoscopy, lab work), ask your doctor whether an imaging center, surgery center or independent lab is an option, and use your insurer's cost estimator before booking. The difference can be thousands of dollars.

**Is this real data or a toy dataset?**
Real. About **10 GB compressed (roughly 35 to 40 GB of raw JSON)** from BCBS Texas's public files, dated November 16, 2026: **24.9 million price records** across 6 networks, about **52,000 providers** and **415 hospitals**, joined with the national provider registry, Census metro areas and Medicare hospital ratings. Every finding uses this real data.

**Can the AI assistant make things up?**
It is built so it cannot get away with it. The assistant (Google's open Gemma model, running on my own server) can only look things up through three tools. Code then checks that **every number in its answer appears in the data it looked up**; if not, it must rewrite, and a second failure marks the answer wrong. It is tested on 25 questions whose correct answers come straight from the published numbers (the bar is 23 of 25). It scored **22 of 25** on the first full run. All 3 misses had one cause (the model guessed database labels such as 'Houston' instead of the full metro name), which is now fixed: the 3 questions pass on rerun. No AI runs on the website.

**Was any made-up data used?**
None in the findings. Some automated tests use small hand-written stand-ins (for example, a scripted fake AI reply that checks the code handles it correctly). Each of those files says so at the top.

**Would counting other kinds of contracts change this?**
No. A few contracts pay by the day, or as a percent of the hospital's own list price, so they can't be compared as dollar amounts and are left out. They are less than 1% of all prices. In Dallas, the 81 hospitals with dollar prices already range from $750 to $6,561 for the same CT scan, and adding more hospitals can't make those prices equal.

**What will I actually pay?**
The prices here are the total the insurer allows: its share plus yours. Your share depends on your plan. For a CT scan ($1,764 at a typical hospital vs $261 at an imaging center):
- Before you meet your deductible: up to the full price.
- After it, with 20% coinsurance: about $353 vs $52.
- With a flat copay: your plan's copay.
- After your out-of-pocket maximum: nothing.

Hospitals usually send a second, smaller bill from the doctor who reads the scan. In network, no one can bill you more than your share.

**I'm not a member of this insurer. Is this useful to me?**
The exact prices only apply to this insurer's members. Other insurers negotiate their own, and uninsured patients pay cash prices. The pattern holds widely, though: national studies across many insurers find the same large hospital markups and the same weak link between price and quality. Check your own insurer's cost estimator. If you are uninsured, ask for the cash price and a written good-faith estimate, which federal law lets you request.

**Can a clinic charge hospital prices?**
Yes. Some clinics are owned by hospitals and bill as part of the hospital. Before booking, ask: "Do you bill as a hospital or as an independent center?"

## How it works

    BCBS Texas public files (about 10 GB compressed)
      -> streaming extract: 6 networks, 74 procedures, about 300 MB of memory
      -> Parquet files
      -> DuckDB warehouse: providers, hospitals, metro areas, Medicare ratings
      -> quality checks and statistics
      -> small JSON files -> static website (GitHub Pages)
                          -> AI assistant (3 tools, grounding check, 25-question eval)

Data traps handled: percentage-based and per-day prices kept separate from dollar prices, facility fees kept separate from doctor fees, partial-service price codes excluded, placeholder fee-schedule prices kept out, person names fixed using the national provider registry, hospitals with several tax IDs merged, and fully reproducible results (two full rebuilds give identical output).

## Run it yourself

**Hardware:** 4 CPU cores, 16 GB RAM and about 60 GB of free disk for the pipeline; the AI assistant needs about 15 GB more RAM. I used an Oracle Cloud ARM server (23 GB RAM, no GPU), where each AI answer takes about a minute.

    make install      # Python 3.10+, creates the environment
    make fetch        # downloads the public files (about 11 GB)
    make all          # extract, build the warehouse, analyze, export the website data
    make test         # unit, integration and characterization tests
    make serve        # view the website at localhost:8000
    pricetx ask "How much is a brain MRI in Houston on Blue Essentials?"   # needs Ollama + Gemma
    pricetx eval      # the 25-question test

## Design choices

- **DuckDB instead of a database server:** the whole warehouse is one file, with no server to run or pay for.
- **Make and a CLI instead of Airflow:** the data updates a few times a year, so a scheduler adds complexity without benefit.
- **A static website instead of a live app:** free hosting, nothing to attack, and no AI running in public.
- **Tests:** unit tests, integration tests on the real data, and characterization tests that lock every published number, so a code change cannot silently alter a finding.

## Limits

- One insurer (BCBS Texas), one snapshot (November 2026), 74 procedures.
- Negotiated rates are not out-of-pocket costs.
- Medicare star ratings are one view of quality.
- Procedure descriptions are my own plain-English labels (the official descriptions are copyrighted).
- Prostate biopsy (55700) had no prices in any network.
- **Some contracts are left out on purpose.** A few contracts pay a hospital by the day, or as a percent of its own list price, instead of a set dollar amount. These can't be compared fairly, so they are not included. Hospital-stay prices only cover hospitals paid a set amount.
- **One price per hospital.** A few hospitals have more than one price for the same procedure. In those cases one typical price is used, so no hospital counts twice.

## Sources

CMS Transparency in Coverage files (BCBS Texas), NPPES national provider registry, Census 2020 ZIP-to-county relationship file, OMB 2023 metro definitions, Medicare Hospital Compare.

## Data and verification

### The findings and how each was checked

| Finding | Evidence | How it was checked |
|---|---|---|
| Hospitals are paid several times more than standalone centers for the same procedure | Abdominal CT $1,764 vs $261 (6.8x), brain MRI 4.3x, lower-back X-ray 12.1x, colonoscopy 2.2x (statewide, Blue Choice PPO) | Rerun from the warehouse; same direction as JAMA Health Forum and Mathematica studies |
| Prices vary widely between hospitals in the same city | Dallas abdominal CT on Blue Choice PPO: $750 to $6,561 across 81 hospitals (8.75x) | Rerun from the warehouse |
| A higher price does not reliably mean higher quality | 87 rated hospitals: rank correlation 0.29 overall, about 0.1 within a city; 9 of 45 top-rated hospitals paid below typical | Rerun from the warehouse; consistent with RAND and Journal of the American Heart Association studies |
| Imaging centers are paid near or below Medicare | 99 of 114 imaging centers are paid less than Medicare's 2026 national rate ($300.27) for an abdominal CT | Traced to the raw contracts |

### Verification steps

1. **Every published number against the database.** A read-only script recomputed each figure in this README and on the site from the warehouse. 24 of 24 matched, covering scale, the Dallas CT range, the hospital vs cheaper-setting prices, the star-rating results and the AI score.
2. **Site against the AI's tools.** All 2,584 price ranges shown on the site match what the assistant's price tool returns.
3. **Suspicious values traced to source.** The $261 imaging-center CT is below Medicare, so it was checked against the raw contracts: all 114 centers have negotiated, full-scan rates with no partial-scan modifiers. The price is real.
4. **Outside research.** The size and direction of each finding agree with published studies: hospital colonoscopy facility fees about 55% higher in the same county (JAMA Health Forum, 2023), hospital radiology prices 2 to 6 times Medicare (Johns Hopkins, 2021), and little link between star ratings and price (RAND). The gaps here run larger because they are statewide medians.
5. **Automated tests.** 82 unit and integration tests, ruff and mypy, run by GitHub Actions on every push.

### Datasets used

| Dataset | Publisher | What it adds |
|---|---|---|
| Transparency in Coverage in-network rate files, 6 networks, dated November 16, 2026 | BCBS Texas | Every negotiated price: 24.9 million records, about 10 GB compressed |
| NPPES national provider registry | CMS | Provider names, addresses and provider types |
| 2020 ZCTA-to-county relationship file | US Census Bureau | ZIP code to county |
| 2023 metro area (CBSA) definitions | OMB | County to metro area |
| Hospital General Information | CMS | Medicare overall star ratings |
| Hospital Enrollments and Additional NPIs | CMS | Links hospitals' provider IDs to their Medicare IDs |

<details>
<summary>Database tables, for technical readers</summary>


| Table | Rows | Holds |
|---|---|---|
| rates (view over Parquet) | 24,898,816 | Every raw price record |
| group_providers (view) | 38,697,099 | Which providers each price applies to |
| dim_network | 6 | The 6 BCBS Texas networks |
| dim_procedure | 74 | The procedures covered, with plain-language labels |
| dim_business | 52,347 | One row per provider tax ID, with metro and facility type |
| fact_business_price | 8,854,118 | One price per provider, procedure and network |
| agg_procedure_metro | 47,375 | Low, typical and high price by metro area (the site's ranges) |
| agg_procedure_facility | 4,197 | Typical price by facility type |
| agg_hospital_vs_alternative | 230 | Hospital vs cheaper-setting comparisons |
| contract_mix | 1,736 | Contract types behind each procedure's prices |
| dim_hospital_quality | 5,435 | Medicare star ratings for every US hospital |
| bridge_npi_ccn, bridge_tin_ccn | 11,912 and 785 | Links between prices and rated hospitals |
| business_quality, hospital_price_index, hospital_value | 519, 362 and 148 | Price index and rating per hospital |

The raw files and the warehouse are not committed (about 10 GB). The pipeline rebuilds them from the public sources.

</details>

## Skills this project uses

- **Data engineering:** streaming roughly 35 to 40 GB of JSON with around 300 MB of memory, Parquet files, a DuckDB warehouse, and builds that give the same result every time.
- **Data cleaning:** spotting and fixing messy real-world data (fake fee-list prices, person names in place of business names, hospitals under several tax IDs).
- **Statistics:** percentiles, a hospital price index, and rank correlation with confidence intervals.
- **AI agents:** a language model that decides which tool to call (procedure search, price lookup, read-only SQL), checks its own answers against the data, rewrites when a number is not supported, and is scored on a 25-question test.
- **Self-hosted AI:** an open model (Gemma via Ollama) running on my own cloud server, with no paid AI services.
- **Software engineering:** a Python package with a command-line tool; unit, integration and characterization tests; test-driven development; linting and type checks; GitHub Actions CI.
- **Security:** a read-only database, SQL locked down (no file access, time limit, row limit), and a static website with nothing to attack.
- **Web:** an interactive static site with search, clickable charts, shareable links, dark mode and phone support.
- **Communication:** turning 10 GB of unreadable files into plain-English answers.
