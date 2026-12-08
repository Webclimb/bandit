"""Pull account rows from the LinkedIn Company Intelligence API (or a local fixture).

API: GET https://api.linkedin.com/rest/accountIntelligence?q=account
Docs: https://learn.microsoft.com/en-us/linkedin/marketing/account-intel/account-intel-api
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Iterable
from urllib.parse import quote, urlparse

import requests

from .models import METRIC_FIELDS, Account, WindowStats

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
