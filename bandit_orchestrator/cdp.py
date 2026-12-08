"""BigQuery CDP: the system of record for what each run decided and why.

Tables in CDP_DATASET (created on first run, all appends except `accounts`):

  runs                one row per run: inputs, rules (full JSON + hash), code version, counts, status
  decision_log        one row per account per run: features, segment, bucket, rule, reason, control flag,
                      previous bucket and the date the account entered its current bucket
  segments            one row per segment per run: bucket, rule, reason, sizes
  accounts            current profile per company (MERGEd after each run): firmographics, current
                      segment and bucket, bucket_since, first/last seen
  raw_engagement_snapshots   API rows as pulled (only when SOURCE=linkedin; the BigQuery source
                      already has them)

The run reads `accounts` before deciding, so each decision knows the account's previous bucket and
how long it has been there (the basis for a minimum dwell period).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from dataclasses import dataclass

from .models import Bucket, Decision

log = logging.getLogger(__name__)

_DATASET_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_]+$")

# name, type, mode, description
RUNS = [
    ("run_id", "STRING", "REQUIRED", "Unique id of the run"),
    ("run_date", "DATE", "REQUIRED", "Logical date of the run"),
    ("started_at", "TIMESTAMP", "REQUIRED", ""),
    ("finished_at", "TIMESTAMP", "NULLABLE", ""),
    ("status", "STRING", "REQUIRED", "succeeded | failed"),
    ("error", "STRING", "NULLABLE", "Error message when status = failed"),
    ("source", "STRING", "REQUIRED", "bigquery | linkedin | fixture"),
    ("source_ref", "STRING", "NULLABLE", "Source table, ad account or fixture file"),
    ("snapshot_dates", "STRING", "NULLABLE", "JSON: lookback window -> snapshot_date read"),
    ("lookback_windows", "STRING", "REPEATED", ""),
    ("policy", "STRING", "REQUIRED", "Policy name and version, e.g. rules-v1"),
    ("rules_sha256", "STRING", "REQUIRED", "Hash of the funnel rules file used"),
    ("rules_json", "STRING", "REQUIRED", "Full funnel rules used, for audit"),
    ("control_pct", "FLOAT", "REQUIRED", ""),
    ("control_salt", "STRING", "REQUIRED", ""),
    ("code_version", "STRING", "NULLABLE", "Git commit of the orchestrator"),
    ("run_by", "STRING", "NULLABLE", "Who or what started the run (RUN_BY env, else OS user)"),
    ("accounts_seen", "INTEGER", "NULLABLE", ""),
    ("accounts_awareness", "INTEGER", "NULLABLE", "Treatment accounts in awareness"),
    ("accounts_mid_funnel", "INTEGER", "NULLABLE", "Treatment accounts in mid funnel"),
    ("accounts_lower_funnel", "INTEGER", "NULLABLE", "Treatment accounts in lower funnel"),
    ("accounts_control", "INTEGER", "NULLABLE", "Control holdout accounts"),
    ("accounts_changed", "INTEGER", "NULLABLE", "Accounts whose bucket changed since their last run"),
    ("output_uri", "STRING", "NULLABLE", "Where files (report, lists) were written"),
]

DECISION_LOG = [
    ("run_id", "STRING", "REQUIRED", ""),
    ("run_date", "DATE", "REQUIRED", ""),
    ("company_key", "STRING", "REQUIRED", "LinkedIn page URL, else domain:, else name:"),
    ("company_name", "STRING", "NULLABLE", ""),
    ("company_website", "STRING", "NULLABLE", ""),
    ("company_page_url", "STRING", "NULLABLE", ""),
    ("company_size", "STRING", "NULLABLE", ""),
    ("industry", "STRING", "NULLABLE", ""),
    ("country_code", "STRING", "NULLABLE", ""),
    ("size_band", "STRING", "NULLABLE", "SMB | MID | ENT | UNKNOWN"),
    ("tier", "STRING", "NULLABLE", "COLD | WARM | HOT | HAND_RAISER"),
    ("momentum", "STRING", "NULLABLE", "SURGING | STEADY | COOLING"),
    ("velocity_7_30", "FLOAT", "NULLABLE", "Daily engagements 7D / 30D"),
    ("hand_raises", "FLOAT", "NULLABLE", "Leads + qualified leads + conversions, longest window"),
    ("intent_score", "FLOAT", "NULLABLE", "0-100 ranking score"),
    ("window_metrics", "STRING", "NULLABLE", "JSON: per window engagement level and metrics used"),
    ("segment", "STRING", "REQUIRED", "SIZE·TIER·MOMENTUM"),
    ("bucket", "STRING", "REQUIRED", "awareness | mid_funnel | lower_funnel"),
    ("previous_bucket", "STRING", "NULLABLE", "Bucket on the account's previous run"),
    ("bucket_changed", "BOOLEAN", "NULLABLE", ""),
    ("bucket_since", "DATE", "NULLABLE", "Date the account entered this bucket"),
    ("is_control", "BOOLEAN", "REQUIRED", "Held out: not moved, lift baseline"),
    ("action", "STRING", "REQUIRED", "push_<bucket> | hold_control"),
    ("rule_id", "STRING", "REQUIRED", "Rule that fired"),
    ("reason", "STRING", "NULLABLE", "Why, in words"),
    ("policy", "STRING", "REQUIRED", ""),
]

SEGMENTS = [
    ("run_id", "STRING", "REQUIRED", ""),
    ("run_date", "DATE", "REQUIRED", ""),
    ("segment", "STRING", "REQUIRED", ""),
    ("bucket", "STRING", "REQUIRED", ""),
    ("rule_id", "STRING", "REQUIRED", ""),
    ("reason", "STRING", "NULLABLE", ""),
    ("accounts", "INTEGER", "REQUIRED", ""),
    ("treatment", "INTEGER", "REQUIRED", ""),
    ("control", "INTEGER", "REQUIRED", ""),
    ("avg_intent", "FLOAT", "NULLABLE", ""),
]

ACCOUNTS = [
    ("company_key", "STRING", "REQUIRED", ""),
    ("company_name", "STRING", "NULLABLE", ""),
    ("company_website", "STRING", "NULLABLE", ""),
    ("company_page_url", "STRING", "NULLABLE", ""),
    ("company_size", "STRING", "NULLABLE", ""),
    ("industry", "STRING", "NULLABLE", ""),
    ("country_code", "STRING", "NULLABLE", ""),
    ("first_seen_date", "DATE", "NULLABLE", ""),
    ("last_seen_date", "DATE", "NULLABLE", ""),
    ("last_run_id", "STRING", "NULLABLE", ""),
    ("current_segment", "STRING", "NULLABLE", ""),
    ("current_bucket", "STRING", "NULLABLE", ""),
    ("bucket_since", "DATE", "NULLABLE", ""),
    ("is_control", "BOOLEAN", "NULLABLE", ""),
    ("tier", "STRING", "NULLABLE", ""),
    ("momentum", "STRING", "NULLABLE", ""),
    ("intent_score", "FLOAT", "NULLABLE", ""),
    ("updated_at", "TIMESTAMP", "NULLABLE", ""),
]

TABLES = {
    # table: (schema, partition column, cluster columns)
    "runs": (RUNS, "run_date", ["status"]),
    "decision_log": (DECISION_LOG, "run_date", ["bucket", "company_key"]),
    "segments": (SEGMENTS, "run_date", ["bucket"]),
    "accounts": (ACCOUNTS, None, ["current_bucket", "company_key"]),
}

# Columns copied from the decision row into the accounts profile on every run.
_PROFILE_UPDATE = {
    "company_name": "company_name", "company_website": "company_website", "company_page_url": "company_page_url",
    "company_size": "company_size", "industry": "industry", "country_code": "country_code",
    "last_seen_date": "run_date", "last_run_id": "run_id", "current_segment": "segment",
    "current_bucket": "bucket", "bucket_since": "bucket_since", "is_control": "is_control",
    "tier": "tier", "momentum": "momentum", "intent_score": "intent_score",
}


@dataclass
class PriorState:
    bucket: Bucket | None
    bucket_since: str | None
    last_seen_date: str | None


def _schema(fields):
    from google.cloud import bigquery

    return [bigquery.SchemaField(n, t, mode=m, description=d or None) for n, t, m, d in fields]


def merge_sql(dataset: str) -> str:
    cols = ["company_key", "first_seen_date", *_PROFILE_UPDATE, "updated_at"]
    vals = ["S.company_key", "S.run_date", *(f"S.{v}" for v in _PROFILE_UPDATE.values()), "CURRENT_TIMESTAMP()"]
    sets = ", ".join(f"{k} = S.{v}" for k, v in _PROFILE_UPDATE.items())
    return f"""
MERGE `{dataset}.accounts` T
USING (SELECT * FROM `{dataset}.decision_log` WHERE run_date = @run_date AND run_id = @run_id) S
ON T.company_key = S.company_key
WHEN MATCHED THEN UPDATE SET {sets}, updated_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT ({", ".join(cols)}) VALUES ({", ".join(vals)})
"""


class CdpStore:
    def __init__(self, dataset: str, location: str = "US", client=None):
        if not _DATASET_RE.match(dataset):
            raise ValueError(f"CDP_DATASET must be project.dataset, got {dataset!r}")
        self.dataset = dataset
        self.location = location
        if client is None:
            from google.cloud import bigquery

            client = bigquery.Client(project=dataset.split(".")[0], location=location)
        self.client = client

    # --- setup -------------------------------------------------------------------------------
    def ensure(self) -> None:
        """Create the dataset and tables if they don't exist. Never alters existing tables."""
        from google.cloud import bigquery

        ds = bigquery.Dataset(self.dataset)
        ds.location = self.location
        ds.description = "Bandit orchestration CDP: run, decision and account records"
        self.client.create_dataset(ds, exists_ok=True)
        for name, (fields, partition, cluster) in TABLES.items():
            table = bigquery.Table(f"{self.dataset}.{name}", schema=_schema(fields))
            if partition:
                table.time_partitioning = bigquery.TimePartitioning(field=partition)
            table.clustering_fields = cluster
            self.client.create_table(table, exists_ok=True)

    # --- read --------------------------------------------------------------------------------
    def prior_state(self) -> dict[str, PriorState]:
        sql = f"SELECT company_key, current_bucket, bucket_since, last_seen_date FROM `{self.dataset}.accounts`"
        out = {}
        for r in self.client.query(sql).result():
            r = dict(r)
            bucket = r.get("current_bucket")
            out[r["company_key"]] = PriorState(
                bucket=Bucket(bucket) if bucket in {b.value for b in Bucket} else None,
                bucket_since=str(r["bucket_since"]) if r.get("bucket_since") else None,
                last_seen_date=str(r["last_seen_date"]) if r.get("last_seen_date") else None,
            )
        log.info("CDP: read prior state for %d accounts", len(out))
        return out

    # --- write -------------------------------------------------------------------------------
    def _load(self, table: str, rows: list[dict], fields=None) -> None:
        if not rows:
            return
        from google.cloud import bigquery

        cfg = bigquery.LoadJobConfig(write_disposition="WRITE_APPEND")
        if fields is None:  # raw snapshots: shape follows the API
            cfg.autodetect = True
            cfg.schema_update_options = [bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION]
        else:
            cfg.schema = _schema(fields)
        self.client.load_table_from_json(rows, f"{self.dataset}.{table}", job_config=cfg).result()
        log.info("CDP: %s +%d rows", table, len(rows))

    def write_run(self, run_row: dict, decision_rows: list[dict], segment_rows: list[dict],
                  raw_rows: list[dict] | None = None) -> None:
        """Write decisions first, update profiles, and record the run last so `runs` lists only complete runs."""
        from google.cloud import bigquery

        self._load("decision_log", decision_rows, DECISION_LOG)
        self._load("segments", segment_rows, SEGMENTS)
        if raw_rows:
            self._load("raw_engagement_snapshots", raw_rows)
        params = [
            bigquery.ScalarQueryParameter("run_id", "STRING", run_row["run_id"]),
            bigquery.ScalarQueryParameter("run_date", "DATE", run_row["run_date"]),
        ]
        self.client.query(merge_sql(self.dataset), job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
        log.info("CDP: accounts profile merged")
        self._load("runs", [run_row], RUNS)

    def record_failure(self, run_row: dict) -> None:
        try:
            self._load("runs", [run_row], RUNS)
        except Exception:  # never hide the original error
            log.exception("CDP: could not record the failed run")


def apply_history(decisions: list[Decision], prior: dict[str, PriorState], run_date: str) -> None:
    """Fill previous_bucket and bucket_since from the CDP profile."""
    for d in decisions:
        p = prior.get(d.features.account.key)
        d.previous_bucket = p.bucket if p else None
        if p and p.bucket == d.bucket and p.bucket_since:
            d.bucket_since = p.bucket_since
        else:
            d.bucket_since = run_date


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def window_metrics_json(decision: Decision) -> str:
    return json.dumps({
        w: {"engagementLevel": ws.engagement_level, **{k: v for k, v in ws.metrics.items() if v}}
        for w, ws in decision.features.account.windows.items()
    }, sort_keys=True)
