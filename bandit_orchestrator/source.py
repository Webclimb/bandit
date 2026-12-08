"""Pull account rows from the Company Intelligence BigQuery snapshot table, the API, or a local fixture.

API: GET https://api.linkedin.com/rest/accountIntelligence?q=account
Docs: https://learn.microsoft.com/en-us/linkedin/marketing/account-intel/account-intel-api
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, urlparse

import requests

from .models import METRIC_FIELDS, WINDOWS, Account, WindowStats

log = logging.getLogger(__name__)

API_URL = "https://api.linkedin.com/rest/accountIntelligence"
PAGE_SIZE = 500  # API max is 1,000; LinkedIn recommends 500 or lower


class CompanyIntelligenceClient:
    def __init__(self, ad_account_id: str, access_token: str, api_version: str = "202606",
                 session: requests.Session | None = None, max_retries: int = 5):
        self.account_urn = f"urn:li:sponsoredAccount:{ad_account_id}"
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {access_token}",
            "LinkedIn-Version": api_version,
            "X-Restli-Protocol-Version": "2.0.0",
        })
        self.max_retries = max_retries

    def _url(self, window: str, start: int) -> str:
        # Rest.li complex values must keep their parentheses and colons unescaped,
        # so the query string is built by hand rather than with requests' params=.
        return (
            f"{API_URL}?q=account&start={start}&count={PAGE_SIZE}"
            f"&account={quote(self.account_urn, safe='')}"
            f"&filterCriteria=(lookbackWindow:{window})"
        )

    def _get(self, url: str) -> dict:
        for attempt in range(self.max_retries):
            resp = self.session.get(url, timeout=60)
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = min(60, 2 ** attempt)
                log.warning("accountIntelligence %s, retrying in %ss", resp.status_code, wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        resp.raise_for_status()
        raise RuntimeError(f"accountIntelligence kept failing: {url}")

    def fetch_window(self, window: str) -> list[dict]:
        rows: list[dict] = []
        start = 0
        while True:
            page = self._get(self._url(window, start))
            elements = page.get("elements", [])
            rows.extend(elements)
            total = page.get("paging", {}).get("total")
            start += len(elements)
            if not elements or (total is not None and start >= total):
                break
        log.info("%s: %d companies", window, len(rows))
        return rows

    def fetch(self, windows: Iterable[str]) -> dict[str, list[dict]]:
        return {w: self.fetch_window(w) for w in windows}


def load_fixture(path: Path, windows: Iterable[str]) -> dict[str, list[dict]]:
    data = json.loads(Path(path).read_text())
    return {w: data.get(w, []) for w in windows}


def company_key(row: dict) -> str:
    """Stable id for a company. The API returns no company id, so use the page URL, then domain, then name."""
    page = (row.get("companyPageUrl") or "").strip().lower().rstrip("/")
    if page:
        return page.replace("https://", "").replace("http://", "").replace("www.", "")
    site = (row.get("companyWebsite") or "").strip().lower()
    if site:
        host = urlparse(site if "//" in site else f"http://{site}").netloc
        return "domain:" + host.removeprefix("www.")
    return "name:" + (row.get("companyName") or "").strip().lower()


def merge_windows(raw: dict[str, list[dict]]) -> list[Account]:
    """Merge per-window rows into one Account per company."""
    accounts: dict[str, Account] = {}
    for window, rows in raw.items():
        for row in rows:
            key = company_key(row)
            if key in ("name:", "domain:"):
                continue
            acct = accounts.get(key)
            if acct is None:
                acct = accounts[key] = Account(key=key, name=row.get("companyName") or key)
            # Firmographics: keep the first non-empty value seen.
            acct.website = acct.website or row.get("companyWebsite")
            acct.page_url = acct.page_url or row.get("companyPageUrl")
            acct.company_size = acct.company_size or row.get("companySize")
            acct.industry = acct.industry or row.get("industry")
            acct.country_code = acct.country_code or row.get("countryCode")
            acct.windows[window] = WindowStats(
                engagement_level=row.get("engagementLevel"),
                metrics={f: float(row.get(f) or 0) for f in METRIC_FIELDS},
            )
    return sorted(accounts.values(), key=lambda a: a.key)


# --- BigQuery source -------------------------------------------------------------------------
# Reads the existing Company Intelligence snapshot table (schema: COMPANIES_INTELLIGENCE_ACCOUNT_PROD),
# which already stores the API fields plus report_type, account_id, lookback_window, campaign_id,
# campaign_group_id, ad_set_id, ad_segments_queried, snapshot_date and _ingested_at.

_TABLE_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_$-]+$")
SCOPE_COLUMNS = ("campaign_id", "campaign_group_id", "ad_set_id", "ad_segments_queried")


def normalize_window(value) -> str | None:
    """Accept LAST_30_DAYS, 30, '30d', 'last 30 days' and map to the API enum."""
    if value is None:
        return None
    digits = re.findall(r"\d+", str(value))
    if not digits:
        return None
    window = f"LAST_{int(digits[0])}_DAYS"
    return window if window in WINDOWS else None


def bigquery_sql(table: str, account_id: str | None, report_type: str | None, account_level_only: bool) -> str:
    if not _TABLE_RE.match(table):
        raise ValueError(f"BQ_SOURCE_TABLE must be project.dataset.table, got {table!r}")
    filters = ["TRUE"]
    if account_id:
        filters.append("account_id = @account_id")
    if report_type:
        filters.append("report_type = @report_type")
    if account_level_only:
        # Account-wide rows only: a row scoped to a campaign, group, ad set or segment would double count.
        filters += [f"NULLIF({c}, '') IS NULL" for c in SCOPE_COLUMNS]
    where = " AND ".join(filters)
    return f"""
WITH scoped AS (SELECT * FROM `{table}` WHERE {where}),
latest AS (SELECT lookback_window, MAX(snapshot_date) AS snapshot_date FROM scoped GROUP BY lookback_window)
SELECT s.* FROM scoped s
JOIN latest l USING (lookback_window, snapshot_date)
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY s.lookback_window, COALESCE(s.companyPageUrl, s.companyWebsite, s.companyName)
  ORDER BY s._ingested_at DESC) = 1
"""


def load_bigquery(table: str, windows: Iterable[str], account_id: str | None = None,
                  report_type: str | None = None, account_level_only: bool = True, client=None) -> dict[str, list[dict]]:
    """Latest snapshot per lookback window from the snapshot table, grouped like the API output."""
    from google.cloud import bigquery  # optional dependency, only on GCP

    client = client or bigquery.Client()
    params = []
    if account_id:
        params.append(bigquery.ScalarQueryParameter("account_id", "STRING", account_id))
    if report_type:
        params.append(bigquery.ScalarQueryParameter("report_type", "STRING", report_type))
    sql = bigquery_sql(table, account_id, report_type, account_level_only)
    rows = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
    wanted = set(windows)
    out: dict[str, list[dict]] = {w: [] for w in windows}
    skipped: dict[str, int] = {}
    for r in rows:
        r = dict(r)
        w = normalize_window(r.get("lookback_window"))
        if w in wanted:
            out[w].append(r)
        else:
            key = str(r.get("lookback_window"))
            skipped[key] = skipped.get(key, 0) + 1
    for w, rs in out.items():
        log.info("%s: %d companies (snapshot %s)", w, len(rs), rs[0].get("snapshot_date") if rs else "none")
    if skipped:
        log.info("ignored rows from other windows: %s", skipped)
    return out
