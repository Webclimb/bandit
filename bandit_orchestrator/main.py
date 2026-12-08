"""Entry point: python -m bandit_orchestrator.main  (Cloud Run Job command)."""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter

from .config import Settings
from .features import build_features
from .policy import RulePolicy, ThompsonPolicy, decide
from .report import render_report
from .sinks import Writer, segment_summary, write_bigquery, write_outputs
from .source import CompanyIntelligenceClient, load_bigquery, load_fixture, merge_windows

log = logging.getLogger("bandit_orchestrator")


def run(settings: Settings) -> dict:
    run_date = settings.run_date.isoformat()
    log.info("run %s · source=%s · windows=%s · policy=%s", run_date, settings.source, settings.windows, settings.policy)

    # 1. Ingest
    if settings.source == "bigquery":
        raw = load_bigquery(settings.bq_source_table, settings.windows, settings.ad_account_id,
                            settings.bq_report_type, settings.bq_account_level_only)
        provenance = f"BQ {settings.bq_source_table} · latest snapshot per window"
    elif settings.source == "linkedin":
        client = CompanyIntelligenceClient(settings.ad_account_id, settings.access_token, settings.api_version)
        raw = client.fetch(settings.windows)
        provenance = f"LINKEDIN accountIntelligence · sponsoredAccount {settings.ad_account_id}"
    else:
        raw = load_fixture(settings.fixture_path, settings.windows)
        provenance = f"FIXTURE {settings.fixture_path.name}"

    # 2. Features
    accounts = merge_windows(raw)
    features = [build_features(a) for a in accounts]

    # 3. Segment + bucket
    rules = RulePolicy.from_file(settings.rules_path)
    policy = rules if settings.policy == "rules" else ThompsonPolicy(rules, outcomes={})  # outcomes: V2, from BigQuery
    decisions = decide(features, policy, settings.control_pct, settings.control_salt)

    # 4. Outputs
    segments = segment_summary(decisions)
    html = render_report(decisions, run_date, settings.source, settings.windows, segments, provenance)
    paths = write_outputs(Writer(settings.output_dir), decisions, run_date, html)
    if settings.bq_dataset:
        # Snapshots already live in BigQuery when that is the source; only log decisions then.
        write_bigquery(settings.bq_dataset, decisions, None if settings.source == "bigquery" else raw, run_date)

    counts = Counter("control" if d.is_control else d.bucket.value for d in decisions)
    summary = {"run_date": run_date, "accounts": len(decisions), "segments": len(segments),
               "buckets": dict(counts), "outputs": paths}
    log.info("done: %s", json.dumps(summary))
    return summary


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        summary = run(Settings.from_env())
    except Exception:
        log.exception("run failed")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
