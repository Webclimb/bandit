"""Entry point: python -m bandit_orchestrator.main  (local runs and the Cloud Run Job)."""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import os
import subprocess
import sys
import uuid
from collections import Counter

from . import __version__
from .cdp import CdpStore, apply_history, now_iso
from .config import REPO_DIR, Settings, load_dotenv
from .features import build_features
from .models import Bucket
from .policy import RulePolicy, ThompsonPolicy, decide
from .report import render_report
from .sinks import Writer, decision_rows, segment_summary, write_outputs
from .source import CompanyIntelligenceClient, company_key, load_bigquery, load_fixture, merge_windows

log = logging.getLogger("bandit_orchestrator")


def code_version() -> str:
    if os.environ.get("GIT_SHA"):
        return os.environ["GIT_SHA"]
    try:
        sha = subprocess.run(["git", "-C", str(REPO_DIR), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        return f"{__version__}+{sha}"
    except Exception:
        return __version__


def run_by() -> str:
    if os.environ.get("RUN_BY"):
        return os.environ["RUN_BY"]
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def run(settings: Settings, cdp: CdpStore | None = None) -> dict:
    run_date = settings.run_date.isoformat()
    run_id = f"{run_date}-{uuid.uuid4().hex[:8]}"
    rules_text = settings.rules_path.read_text()
    run_row = {
        "run_id": run_id, "run_date": run_date, "started_at": now_iso(), "status": "failed",
        "source": settings.source, "lookback_windows": list(settings.windows), "policy": "",
        "rules_sha256": hashlib.sha256(rules_text.encode()).hexdigest(), "rules_json": rules_text,
        "control_pct": settings.control_pct, "control_salt": settings.control_salt,
        "code_version": code_version(), "run_by": run_by(), "output_uri": settings.output_dir,
    }
    if settings.cdp_enabled and cdp is None:
        cdp = CdpStore(settings.cdp_dataset, settings.cdp_location)
    log.info("run %s · source=%s · windows=%s · policy=%s · cdp=%s", run_id, settings.source,
             settings.windows, settings.policy, settings.cdp_dataset if cdp else "off")

    try:
        if cdp:
            cdp.ensure()

        # 1. Ingest
        if settings.source == "bigquery":
            raw = load_bigquery(settings.bq_source_table, settings.windows, settings.ad_account_id,
                                settings.bq_report_type, settings.bq_account_level_only)
            run_row["source_ref"] = settings.bq_source_table
            provenance = f"BQ {settings.bq_source_table} · latest snapshot per window"
        elif settings.source == "linkedin":
            client = CompanyIntelligenceClient(settings.ad_account_id, settings.access_token, settings.api_version)
            raw = client.fetch(settings.windows)
            run_row["source_ref"] = f"urn:li:sponsoredAccount:{settings.ad_account_id}"
            provenance = f"LINKEDIN accountIntelligence · sponsoredAccount {settings.ad_account_id}"
        else:
            raw = load_fixture(settings.fixture_path, settings.windows)
            run_row["source_ref"] = settings.fixture_path.name
            provenance = f"FIXTURE {settings.fixture_path.name}"
        run_row["snapshot_dates"] = json.dumps({
            w: str(rows[0].get("snapshot_date")) if rows and rows[0].get("snapshot_date") else None
            for w, rows in raw.items()})

        # 2. Features
        accounts = merge_windows(raw)
        features = [build_features(a) for a in accounts]

        # 3. Segment + bucket, with each account's history from the CDP
        rules = RulePolicy.from_file(settings.rules_path)
        policy = rules if settings.policy == "rules" else ThompsonPolicy(rules, outcomes={})  # outcomes: V2
        run_row["policy"] = policy.name
        decisions = decide(features, policy, settings.control_pct, settings.control_salt)
        apply_history(decisions, cdp.prior_state() if cdp else {}, run_date)

        # 4. Files (report, audience lists) and the CDP record
        segments = segment_summary(decisions)
        html = render_report(decisions, run_date, settings.source, settings.windows, segments, provenance)
        paths = write_outputs(Writer(settings.output_dir), decisions, run_date, html, run_id)

        treatment = Counter(d.bucket for d in decisions if not d.is_control)
        run_row.update({
            "status": "succeeded",
            "accounts_seen": len(decisions),
            **{f"accounts_{b.value}": treatment.get(b, 0) for b in Bucket},
            "accounts_control": sum(d.is_control for d in decisions),
            "accounts_changed": sum(1 for d in decisions if d.previous_bucket and d.previous_bucket != d.bucket),
            "finished_at": now_iso(),
        })
        if cdp:
            raw_rows = None
            if settings.source == "linkedin":  # the BigQuery source already holds its snapshots
                raw_rows = [{"run_id": run_id, "ingestion_date": run_date, "lookback_window": w,
                             "company_key": company_key(r), **r} for w, rows in raw.items() for r in rows]
            cdp.write_run(run_row, decision_rows(decisions, run_date, run_id),
                          [{"run_id": run_id, "run_date": run_date, **s} for s in segments], raw_rows)
    except Exception as exc:
        if cdp:
            run_row.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:2000],
                            "finished_at": now_iso(), "policy": run_row["policy"] or "unknown"})
            cdp.record_failure(run_row)
        raise

    summary = {"run_id": run_id, "run_date": run_date, "accounts": len(decisions), "segments": len(segments),
               "buckets": {**{b.value: treatment.get(b, 0) for b in Bucket}, "control": run_row["accounts_control"]},
               "changed": run_row["accounts_changed"], "cdp": settings.cdp_dataset if cdp else None,
               "outputs": paths}
    log.info("done: %s", json.dumps(summary))
    return summary


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_dotenv()
    try:
        summary = run(Settings.from_env())
    except Exception:
        log.exception("run failed")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
