"""Write run outputs: local folder or gs:// prefix, plus optional BigQuery tables."""

from __future__ import annotations

import csv
import io
import json
import logging
from pathlib import Path

from .models import Bucket, Decision

log = logging.getLogger(__name__)

# LinkedIn Campaign Manager company-list upload template headers.
# Only companyname is required; we fill what the Company Intelligence API gives us.
COMPANY_LIST_HEADERS = [
    "companyname", "companywebsite", "companyemaildomain", "linkedincompanypageurl",
    "stocksymbol", "industry", "city", "state", "companycountry", "zipcode",
]


class Writer:
    """Writes text files under a local directory or a gs://bucket/prefix."""

    def __init__(self, root: str):
        self.root = root.rstrip("/")
        self._bucket = None
        if self.root.startswith("gs://"):
            from google.cloud import storage  # optional dependency, only on GCP

            bucket_name, _, self.prefix = self.root[5:].partition("/")
            self._bucket = storage.Client().bucket(bucket_name)

    def write(self, rel_path: str, text: str, content_type: str = "text/plain") -> str:
        if self._bucket is not None:
            name = f"{self.prefix}/{rel_path}" if self.prefix else rel_path
            self._bucket.blob(name).upload_from_string(text, content_type=content_type)
            return f"gs://{self._bucket.name}/{name}"
        path = Path(self.root) / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)


def decision_rows(decisions: list[Decision], run_date: str) -> list[dict]:
    rows = []
    for d in decisions:
        f, a = d.features, d.features.account
        rows.append({
            "run_date": run_date,
            "company_key": a.key,
            "company_name": a.name,
            "company_website": a.website,
            "company_page_url": a.page_url,
            "company_size": a.company_size,
            "industry": a.industry,
            "country_code": a.country_code,
            "size_band": f.size_band,
            "tier": f.tier,
            "momentum": f.momentum,
            "velocity_7_30": f.velocity_7_30,
            "hand_raises": f.hand_raises,
            "intent_score": f.intent_score,
            "segment": d.segment,
            "bucket": d.bucket.value,
            "is_control": d.is_control,
            "action": "hold_control" if d.is_control else f"push_{d.bucket.value}",
            "rule_id": d.rule_id,
            "policy": d.policy,
        })
    return rows


def segment_summary(decisions: list[Decision]) -> list[dict]:
    segs: dict[str, dict] = {}
    for d in decisions:
        s = segs.setdefault(d.segment, {
            "segment": d.segment, "bucket": d.bucket.value, "rule_id": d.rule_id,
            "accounts": 0, "treatment": 0, "control": 0, "avg_intent": 0.0,
        })
        s["accounts"] += 1
        s["control" if d.is_control else "treatment"] += 1
        s["avg_intent"] += d.features.intent_score
    for s in segs.values():
        s["avg_intent"] = round(s["avg_intent"] / s["accounts"], 1)
    order = {b.value: i for i, b in enumerate(Bucket)}
    return sorted(segs.values(), key=lambda s: (-order[s["bucket"]], -s["accounts"]))


def _csv(rows: list[dict], headers: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _domain(website: str | None) -> str:
    if not website:
        return ""
    host = website.split("//", 1)[-1].split("/", 1)[0].lower()
    return host.removeprefix("www.")


def audience_csv(decisions: list[Decision], bucket: Bucket) -> str:
    """Company list for one bucket, treatment accounts only, highest intent first."""
    chosen = sorted(
        (d for d in decisions if d.bucket == bucket and not d.is_control),
        key=lambda d: -d.features.intent_score,
    )
    rows = [{
        "companyname": d.features.account.name,
        "companywebsite": d.features.account.website or "",
        "companyemaildomain": _domain(d.features.account.website),
        "linkedincompanypageurl": d.features.account.page_url or "",
        "companycountry": d.features.account.country_code or "",
    } for d in chosen]
    return _csv(rows, COMPANY_LIST_HEADERS)


def write_outputs(writer: Writer, decisions: list[Decision], run_date: str, report_html: str) -> dict[str, str]:
    rows = decision_rows(decisions, run_date)
    summary = segment_summary(decisions)
    base = f"run_date={run_date}"
    paths = {
        "decisions": writer.write(f"{base}/decisions.csv", _csv(rows, list(rows[0]) if rows else ["run_date"]), "text/csv"),
        "segments": writer.write(f"{base}/segments.json", json.dumps(summary, indent=2), "application/json"),
        "report": writer.write(f"{base}/report.html", report_html, "text/html"),
    }
    for b in Bucket:
        paths[f"audience_{b.value}"] = writer.write(f"{base}/audiences/{b.value}.csv", audience_csv(decisions, b), "text/csv")
    return paths


def write_bigquery(dataset: str, decisions: list[Decision], raw: dict[str, list[dict]] | None, run_date: str) -> None:
    """Append to <dataset>.decision_log, and to <dataset>.raw_engagement_snapshots when raw is given (tables are auto-created)."""
    from google.cloud import bigquery  # optional dependency, only on GCP

    from .source import company_key

    client = bigquery.Client()
    cfg = bigquery.LoadJobConfig(
        write_disposition="WRITE_APPEND",
        autodetect=True,
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION],
    )
    snapshots = [
        {"ingestion_date": run_date, "lookback_window": w, "company_key": company_key(r), **r}
        for w, rows in (raw or {}).items() for r in rows
    ]
    for table, rows in (("decision_log", decision_rows(decisions, run_date)), ("raw_engagement_snapshots", snapshots)):
        if rows:
            client.load_table_from_json(rows, f"{dataset}.{table}", job_config=cfg).result()
            log.info("BigQuery %s.%s: +%d rows", dataset, table, len(rows))
