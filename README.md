# Bandit orchestration · V1

Proof of concept for LinkedIn ABM audience orchestration. Each run reads account engagement from the
**Company Intelligence** snapshot table in BigQuery (`COMPANIES_INTELLIGENCE_ACCOUNT_PROD`), or straight
from the LinkedIn API, groups accounts into segments, and assigns every segment to one
of three funnel buckets:

| Bucket | Creative | Who lands here (default rules) |
| --- | --- | --- |
| `awareness` | Brand / awareness ads | Cold accounts: little or no engagement |
| `mid_funnel` | Case study / document offer | Warm accounts, hot accounts that are cooling, cold accounts spiking this week |
| `lower_funnel` | "Watch a demo" ad | Hand-raisers (leads, conversions), hot accounts holding or rising, enterprise accounts ramping fast |

The job runs **weekly on Mondays**, after the LinkedIn data is pulled. A deterministic 15% **control holdout** is never moved, so lift can be measured against it later.

## How it works

```
BigQuery snapshot table or Company Intelligence API (7D, 30D, 90D windows)
  → latest snapshot per window, account-wide rows only
  → merge per company (page URL → domain → name)
  → features: size band, engagement tier, 7D-vs-30D momentum, hand-raises, intent score
  → segment = SIZE · TIER · MOMENTUM   (e.g. ENT·HOT·SURGING)
  → bucket per segment from config/funnel_rules.json (first match wins)
  → control holdout (hash of account, stable across runs)
  → outputs
```

**Segment dimensions**

- `size_band`: SMB (≤200), MID (201–1,000), ENT (1,001+), from `companySize`.
- `tier`: `HAND_RAISER` (any lead, qualified lead or conversion), `HOT` (HIGH / VERY_HIGH in any recent window), `WARM` (MEDIUM), `COLD`.
- `momentum`: daily engagements in the last 7 days vs the last 30. `SURGING` ≥ 1.5× (or a two-step jump in engagement level), `COOLING` ≤ 0.5×, otherwise `STEADY`.

Marketing can change which segment goes where by editing `config/funnel_rules.json`; no code change needed.

**Outputs** (under `OUTPUT_DIR/run_date=YYYY-MM-DD/`, local folder or `gs://` prefix):

- `decisions.csv`: one row per account with segment, bucket, control flag, rule and intent score.
- `segments.json`: segment → bucket summary.
- `audiences/{awareness,mid_funnel,lower_funnel}.csv`: company lists in LinkedIn's company-list upload format, control accounts excluded, highest intent first. Upload these to the three matched audiences in Campaign Manager.
- `report.html`: self-contained run report in the Holotable design (dark, with a light toggle).
- **The BigQuery CDP** (below): the record of every run, every decision and why.

## BigQuery CDP: what we did and why

Every run with real data reads from and writes to a BigQuery dataset (`CDP_DATASET`) that acts as our
own CDP and audit trail. Tables are created on the first run (`bandit_orchestrator/cdp.py` holds the schemas).

| Table | Grain | What it holds |
| --- | --- | --- |
| `runs` | one row per run | run id and date, status and error, source and snapshot dates read, the full rules JSON and its hash, policy, control settings, code version, who ran it, counts per bucket, how many accounts changed bucket |
| `decision_log` | account × run | firmographics, features (size band, tier, momentum, velocity, hand-raises, intent score), the per-window metrics used, segment, bucket, **previous bucket**, **bucket since**, control flag, action, rule id and **reason in words** |
| `segments` | segment × run | bucket, rule, reason, account counts |
| `accounts` | one row per company | the current profile: firmographics, current segment and bucket, `bucket_since`, control flag, first and last seen. Updated with a MERGE after each run |
| `raw_engagement_snapshots` | account × window × run | only for `SOURCE=linkedin`; the BigQuery source already keeps its snapshots |

**Read before deciding:** each run reads `accounts` first, so every decision records the account's
previous bucket and how long it has been there. That is the basis for a minimum dwell period later.

**Write order:** `decision_log` and `segments` first, then the `accounts` MERGE, then the `runs` row,
so a run listed as `succeeded` is complete. A run that fails still writes a `runs` row with
`status = failed` and the error.

History tables are partitioned by `run_date` and clustered by bucket and company, so per-run and per-account queries stay cheap.

Example questions:

```sql
-- Why is this account in its bucket, and since when?
SELECT run_date, segment, bucket, previous_bucket, bucket_since, rule_id, reason, is_control
FROM `my-proj.bandit_cdp.decision_log`
WHERE company_key = 'linkedin.com/company/acme' ORDER BY run_date DESC;

-- Which accounts moved bucket this week?
SELECT company_name, previous_bucket, bucket, reason
FROM `my-proj.bandit_cdp.decision_log`
WHERE run_id = (SELECT run_id FROM `my-proj.bandit_cdp.runs` WHERE status = 'succeeded' ORDER BY started_at DESC LIMIT 1)
  AND bucket_changed;

-- What rules were in force on a given run?
SELECT run_id, rules_sha256, rules_json FROM `my-proj.bandit_cdp.runs` WHERE run_date = '2026-12-14';
```

## Run locally

```bash
pip install -r requirements-dev.txt
python -m bandit_orchestrator.main          # uses fixtures/sample_company_intelligence.json (fake companies)
open out/run_date=*/report.html
pytest
```

The fixture run writes files only, unless you set `CDP_DATASET`.

Against the real data, running on your machine: sign in once with
`gcloud auth application-default login`, copy `.env.example` to `.env`, fill in the table and dataset
names, then:

```bash
python -m bandit_orchestrator.main
```

The `.env` file is read automatically (values already in your environment win). With real data the
CDP is on by default; the run stops with a clear message if `CDP_DATASET` is missing, unless you set
`CDP_ENABLED=false`. Your Google account needs BigQuery Data Viewer on the snapshot table, BigQuery Data
Editor on the CDP dataset (or the right to create it) and BigQuery Job User on the project.

`SOURCE=bigquery` takes, for each lookback window, the rows from the latest `snapshot_date`
(one per company, newest `_ingested_at`). By default it keeps only account-wide rows, where
`campaign_id`, `campaign_group_id`, `ad_set_id` and `ad_segments_queried` are empty, so campaign-scoped
pulls don't double count; set `BQ_ACCOUNT_LEVEL_ONLY=false` to turn that off. `LINKEDIN_AD_ACCOUNT_ID`
filters on `account_id`, and `BQ_REPORT_TYPE` filters on `report_type`. `lookback_window` may be stored
as `LAST_30_DAYS`, `30` or `30d`.

Against the API directly:

```bash
SOURCE=linkedin LINKEDIN_AD_ACCOUNT_ID=123456 LINKEDIN_ACCESS_TOKEN=... python -m bandit_orchestrator.main
```

### Settings (environment variables)

| Variable | Default | Notes |
| --- | --- | --- |
| `SOURCE` | `fixture` | `bigquery` to read the snapshot table, `linkedin` to call the API |
| `BQ_SOURCE_TABLE` | – | `project.dataset.table` of Company Intelligence snapshots (required for `bigquery`) |
| `BQ_REPORT_TYPE` | – | Optional `report_type` filter |
| `BQ_ACCOUNT_LEVEL_ONLY` | `true` | Drop rows scoped to a campaign, group, ad set or segment |
| `LINKEDIN_AD_ACCOUNT_ID` | – | Sponsored account id (required for `linkedin`; filters `account_id` for `bigquery`) |
| `LINKEDIN_ACCESS_TOKEN` | – | From Secret Manager on GCP |
| `LINKEDIN_API_VERSION` | `202606` | `companySize`, `industry`, `countryCode` need 202606+ |
| `LOOKBACK_WINDOWS` | `LAST_7_DAYS,LAST_30_DAYS,LAST_90_DAYS` | Must include 7D and 30D |
| `OUTPUT_DIR` | `./out` | Local path or `gs://bucket/prefix` |
| `CDP_DATASET` | – | `project.dataset` for the CDP tables; created if missing (`BQ_DATASET` also accepted) |
| `CDP_LOCATION` | `US` | Location used when creating the dataset |
| `CDP_ENABLED` | on for `bigquery` / `linkedin`, off for `fixture` | `false` to skip the CDP |
| `RUN_BY` | OS user | Recorded on `runs.run_by` |
| `GIT_SHA` | `git rev-parse` | Recorded on `runs.code_version` |
| `CONTROL_PCT` | `0.15` | Share of accounts held out |
| `CONTROL_SALT` | `bandit-v1` | Change only to reshuffle the holdout |
| `POLICY` | `rules` | `thompson` enables the bandit hook (see below) |
| `FUNNEL_RULES_PATH` | `config/funnel_rules.json` | |
| `RUN_DATE` | today | ISO date, for backfills |

## Why a Cloud Run Job (not a Cloud Function)

This is a batch job, not a request handler: it pages through the API for several lookback windows,
writes files and BigQuery tables, and will grow into the full bandit loop (outcome joins, posterior
updates, the Segments API push). A Cloud Run Job fits that better:

- Runs to completion on a schedule with no HTTP endpoint to secure, and retries a failed run.
- Up to 24 h per task, versus a 9 min (1st gen) or 60 min (2nd gen HTTP) Cloud Function limit, so larger accounts and more windows don't need a redesign.
- It is just a container: the same image runs on a laptop, in CI and in GCP, and later stages (model update, simulator) can be added as more jobs or tasks without changing platforms.
- Matches the architecture in the workflow doc (Cloud Scheduler → Cloud Run Job → BigQuery).

A Cloud Function would only win for a tiny, event-triggered step, which this is not.

## Deploy

```bash
PROJECT_ID=my-proj REGION=us-central1 OUTPUT_BUCKET=gs://my-bucket/bandit \
LINKEDIN_AD_ACCOUNT_ID=123456 BQ_SOURCE_TABLE=my-proj.linkedin.COMPANIES_INTELLIGENCE_ACCOUNT_PROD \
CDP_DATASET=my-proj.bandit_cdp ./deploy/deploy.sh
```

Builds from source, deploys the `bandit-orchestrator` job reading the snapshot table (or, with
`SOURCE=linkedin`, calling the API with the token from the `linkedin-access-token` secret), and creates
a weekly Cloud Scheduler trigger: Mondays at 12:00 (`America/Toronto`), after the weekly LinkedIn pull lands in the snapshot table. Override with `SCHEDULE` and `TZ_NAME` if the pull finishes later. One-time IAM and
secret setup is listed at the top of the script.

## Bandit hook

`POLICY=thompson` swaps the rules for Beta-Bernoulli Thompson sampling per (segment, bucket). The rules
act as the prior, so with no outcome data it behaves like the rules with a little exploration. V1 passes
no outcomes yet; V2 reads demo requests and document downloads per segment from BigQuery.

## Not in V1 yet

- **Pushing to LinkedIn audiences through the API.** V1 writes upload-ready company lists; the next step
  is to sync them to three existing DMP segments through the Matched Audiences API (add and remove),
  with a minimum dwell period so accounts don't churn before ads can work.
- **Outcomes and the live bandit**: join CRM demo requests and LinkedIn conversions to `decision_log` in the CDP.
- **Industry names**: `industry` is kept as a URN; map it to names if segments should split by industry.
- Neither the API nor the snapshot table has a company id, so accounts are keyed by LinkedIn page URL, then website domain, then name.
- The Company Intelligence API is a private LinkedIn API; the ad account needs access to it.

Data in `fixtures/` is synthetic (`scripts/make_sample_data.py`), not real companies.
