# Bandit orchestration · V1

Proof of concept for LinkedIn ABM audience orchestration. Each run pulls account engagement from the
LinkedIn **Company Intelligence API**, groups accounts into segments, and assigns every segment to one
of three funnel buckets:

| Bucket | Creative | Who lands here (default rules) |
| --- | --- | --- |
| `awareness` | Brand / awareness ads | Cold accounts: little or no engagement |
| `mid_funnel` | Case study / document offer | Warm accounts, hot accounts that are cooling, cold accounts spiking this week |
| `lower_funnel` | "Watch a demo" ad | Hand-raisers (leads, conversions), hot accounts holding or rising, enterprise accounts ramping fast |

A deterministic 15% **control holdout** is never moved, so lift can be measured against it later.

## How it works

```
Company Intelligence API (7D, 30D, 90D windows)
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
- Optional BigQuery: appends to `decision_log` and `raw_engagement_snapshots` when `BQ_DATASET` is set (tables match the workflow doc and are auto-created).

## Run locally

```bash
pip install -r requirements-dev.txt
python -m bandit_orchestrator.main          # uses fixtures/sample_company_intelligence.json (fake companies)
open out/run_date=*/report.html
pytest
```

Against the real API:

```bash
SOURCE=linkedin LINKEDIN_AD_ACCOUNT_ID=123456 LINKEDIN_ACCESS_TOKEN=... python -m bandit_orchestrator.main
```

### Settings (environment variables)

| Variable | Default | Notes |
| --- | --- | --- |
| `SOURCE` | `fixture` | `linkedin` to call the API |
| `LINKEDIN_AD_ACCOUNT_ID` | – | Sponsored account id (required for `linkedin`) |
| `LINKEDIN_ACCESS_TOKEN` | – | From Secret Manager on GCP |
| `LINKEDIN_API_VERSION` | `202606` | `companySize`, `industry`, `countryCode` need 202606+ |
| `LOOKBACK_WINDOWS` | `LAST_7_DAYS,LAST_30_DAYS,LAST_90_DAYS` | Must include 7D and 30D |
| `OUTPUT_DIR` | `./out` | Local path or `gs://bucket/prefix` |
| `BQ_DATASET` | – | `project.dataset`; unset skips BigQuery |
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
LINKEDIN_AD_ACCOUNT_ID=123456 BQ_DATASET=my-proj.bandit ./deploy/deploy.sh
```

Builds from source, deploys the `bandit-orchestrator` job with the token from the
`linkedin-access-token` secret, and creates a daily Cloud Scheduler trigger. One-time IAM and
secret setup is listed at the top of the script.

## Bandit hook

`POLICY=thompson` swaps the rules for Beta-Bernoulli Thompson sampling per (segment, bucket). The rules
act as the prior, so with no outcome data it behaves like the rules with a little exploration. V1 passes
no outcomes yet; V2 reads demo requests and document downloads per segment from BigQuery.

## Not in V1 yet

- **Pushing to LinkedIn audiences through the API.** V1 writes upload-ready company lists; the next step
  is to sync them to three existing DMP segments through the Matched Audiences API (add and remove),
  with a minimum dwell period so accounts don't churn before ads can work.
- **Outcomes and the live bandit**: join CRM demo requests and LinkedIn conversions to `decision_log`.
- **Industry names**: `industry` is kept as a URN; map it to names if segments should split by industry.
- The Company Intelligence API returns no company id, so accounts are keyed by LinkedIn page URL, then website domain, then name.
- The Company Intelligence API is a private LinkedIn API; the ad account needs access to it.

Data in `fixtures/` is synthetic (`scripts/make_sample_data.py`), not real companies.
