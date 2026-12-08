"""Run settings, read from environment variables (Cloud Run Job env / Secret Manager mounts)."""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path

from .models import WINDOWS

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent


def load_dotenv(path: Path | str = ".env") -> None:
    """Minimal .env loader for local runs: KEY=VALUE lines, existing environment wins."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass(frozen=True)
class Settings:
    source: str  # "bigquery" | "linkedin" | "fixture"
    fixture_path: Path
    ad_account_id: str | None
    access_token: str | None
    api_version: str
    windows: tuple[str, ...]
    rules_path: Path
    output_dir: str  # local path or gs://bucket/prefix
    bq_source_table: str | None  # project.dataset.table with Company Intelligence snapshots
    bq_report_type: str | None  # optional filter on report_type
    bq_account_level_only: bool  # drop rows scoped to a campaign / group / ad set / segment
    cdp_dataset: str | None  # "project.dataset" of the CDP tables (runs, decision_log, segments, accounts)
    cdp_location: str
    cdp_enabled: bool
    control_pct: float
    control_salt: str
    policy: str  # "rules" | "thompson"
    run_date: dt.date

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        e = dict(os.environ if env is None else env)
        windows = tuple(
            w.strip().upper() for w in e.get("LOOKBACK_WINDOWS", "LAST_7_DAYS,LAST_30_DAYS,LAST_90_DAYS").split(",") if w.strip()
        )
        bad = [w for w in windows if w not in WINDOWS]
        if bad:
            raise ValueError(f"Unknown LOOKBACK_WINDOWS {bad}; allowed: {WINDOWS}")
        run_date = dt.date.fromisoformat(e["RUN_DATE"]) if e.get("RUN_DATE") else dt.date.today()
        settings = cls(
            source=e.get("SOURCE", "fixture").lower(),
            fixture_path=Path(e.get("FIXTURE_PATH", REPO_DIR / "fixtures" / "sample_company_intelligence.json")),
            ad_account_id=e.get("LINKEDIN_AD_ACCOUNT_ID") or None,
            access_token=e.get("LINKEDIN_ACCESS_TOKEN") or None,
            api_version=e.get("LINKEDIN_API_VERSION", "202606"),
            windows=windows,
            rules_path=Path(e.get("FUNNEL_RULES_PATH", REPO_DIR / "config" / "funnel_rules.json")),
            output_dir=e.get("OUTPUT_DIR", str(REPO_DIR / "out")),
            bq_source_table=e.get("BQ_SOURCE_TABLE") or None,
            bq_report_type=e.get("BQ_REPORT_TYPE") or None,
            bq_account_level_only=_bool(e.get("BQ_ACCOUNT_LEVEL_ONLY"), True),
            cdp_dataset=e.get("CDP_DATASET") or e.get("BQ_DATASET") or None,
            cdp_location=e.get("CDP_LOCATION", "US"),
            # On by default for real data; fixture runs only write to BigQuery when a dataset is given.
            cdp_enabled=_bool(e.get("CDP_ENABLED"), e.get("SOURCE", "fixture").lower() != "fixture"
                              or bool(e.get("CDP_DATASET") or e.get("BQ_DATASET"))),
            control_pct=float(e.get("CONTROL_PCT", "0.15")),
            control_salt=e.get("CONTROL_SALT", "bandit-v1"),
            policy=e.get("POLICY", "rules").lower(),
            run_date=run_date,
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.source not in {"bigquery", "linkedin", "fixture"}:
            raise ValueError("SOURCE must be 'bigquery', 'linkedin' or 'fixture'")
        if self.source == "bigquery" and not self.bq_source_table:
            raise ValueError("SOURCE=bigquery needs BQ_SOURCE_TABLE (project.dataset.table)")
        if self.source == "linkedin" and not (self.ad_account_id and self.access_token):
            raise ValueError("SOURCE=linkedin needs LINKEDIN_AD_ACCOUNT_ID and LINKEDIN_ACCESS_TOKEN")
        if self.cdp_enabled and not self.cdp_dataset:
            raise ValueError("Set CDP_DATASET (project.dataset) for the BigQuery CDP, or CDP_ENABLED=false to skip it")
        if not 0 <= self.control_pct < 1:
            raise ValueError("CONTROL_PCT must be in [0, 1)")
        if self.policy not in {"rules", "thompson"}:
            raise ValueError("POLICY must be 'rules' or 'thompson'")
        if "LAST_7_DAYS" not in self.windows or "LAST_30_DAYS" not in self.windows:
            raise ValueError("LOOKBACK_WINDOWS must include LAST_7_DAYS and LAST_30_DAYS (momentum needs both)")
