import json
import math

import pytest

from bandit_orchestrator.config import REPO_DIR, Settings
from bandit_orchestrator.features import build_features, velocity_7_30
from bandit_orchestrator.main import run
from bandit_orchestrator.models import Bucket
from bandit_orchestrator.policy import RulePolicy, ThompsonPolicy, decide, in_control, segment_key
from bandit_orchestrator.source import CompanyIntelligenceClient, company_key, merge_windows

RULES = RulePolicy.from_file(REPO_DIR / "config" / "funnel_rules.json")


def row(name, level, eng, size="SIZE_1001_TO_5000", **extra):
    return {"companyName": name, "companyPageUrl": f"https://www.linkedin.com/company/{name.lower()}",
            "companyWebsite": f"http://www.{name.lower()}.example", "companySize": size,
            "engagementLevel": level, "paidEngagements": eng, "organicEngagements": 0, **extra}


def features_for(w7, w30, w90=None):
    raw = {"LAST_7_DAYS": [w7] if w7 else [], "LAST_30_DAYS": [w30] if w30 else [],
           "LAST_90_DAYS": [w90 or w30] if (w90 or w30) else []}
    (acct,) = merge_windows(raw)
    return build_features(acct)


def test_company_key_prefers_page_url_then_domain():
    assert company_key({"companyPageUrl": "https://www.linkedin.com/company/acme/"}) == "linkedin.com/company/acme"
    assert company_key({"companyWebsite": "https://www.acme.com/x"}) == "domain:acme.com"
    assert company_key({"companyName": " Acme "}) == "name:acme"


def test_velocity_and_momentum():
    surging = features_for(row("A", "HIGH", 70), row("A", "MEDIUM", 60))  # 10/day vs 2/day
    assert surging.velocity_7_30 == pytest.approx(5.0)
    assert surging.momentum == "SURGING"
    cooling = features_for(row("B", "LOW", 1), row("B", "MEDIUM", 60))
    assert cooling.momentum == "COOLING"
    (acct,) = merge_windows({"LAST_7_DAYS": [row("C", "LOW", 5)], "LAST_30_DAYS": []})
    assert math.isinf(velocity_7_30(acct))


@pytest.mark.parametrize("w7,w30,bucket", [
    (row("A", "VERY_HIGH", 30), row("A", "HIGH", 120), Bucket.LOWER_FUNNEL),       # hot, steady
    (row("B", "LOW", 1), row("B", "HIGH", 120), Bucket.MID_FUNNEL),               # hot but cooling
    (row("C", "MEDIUM", 14), row("C", "MEDIUM", 60), Bucket.MID_FUNNEL),          # warm
    (row("D", "VERY_LOW", 1), row("D", "LOW", 4), Bucket.AWARENESS),              # cold
    (row("E", "LOW", 2), row("E", "LOW", 8, paidLeads=1), Bucket.LOWER_FUNNEL),   # hand-raiser
    (row("F", "MEDIUM", 70, size="SIZE_10001_OR_MORE"), row("F", "MEDIUM", 60), Bucket.LOWER_FUNNEL),  # ENT warm surge
    (row("G", "MEDIUM", 70, size="SIZE_51_TO_200"), row("G", "MEDIUM", 60), Bucket.MID_FUNNEL),       # SMB warm surge
])
def test_rules(w7, w30, bucket):
    f = features_for(w7, w30)
    assert RULES.choose(f)[0] == bucket


def test_control_is_deterministic_and_roughly_sized():
    keys = [f"k{i}" for i in range(5000)]
    picked = [k for k in keys if in_control(k, 0.15, "salt")]
    assert picked == [k for k in keys if in_control(k, 0.15, "salt")]
    assert 0.12 < len(picked) / len(keys) < 0.18
    assert not any(in_control(k, 0, "salt") for k in keys)


def test_whole_segment_gets_one_bucket():
    feats = [features_for(row(n, "MEDIUM", 14), row(n, "MEDIUM", 60)) for n in ("A", "B", "C")]
    ds = decide(feats, RULES, 0, "s")
    assert len({segment_key(d.features) for d in ds}) == 1
    assert {d.bucket for d in ds} == {Bucket.MID_FUNNEL}


def test_thompson_follows_rules_without_data_and_moves_with_evidence():
    f = features_for(row("C", "MEDIUM", 14), row("C", "MEDIUM", 60))
    cold = ThompsonPolicy(RULES, outcomes={}, seed=1)
    assert sum(cold.choose(f)[0] == Bucket.MID_FUNNEL for _ in range(200)) > 150
    seg = segment_key(f)
    hot = ThompsonPolicy(RULES, outcomes={seg: {"mid_funnel": (1, 400), "lower_funnel": (60, 400)}}, seed=1)
    assert sum(hot.choose(f)[0] == Bucket.LOWER_FUNNEL for _ in range(200)) > 180


class FakeResp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, pages):
        self.pages, self.urls, self.headers = list(pages), [], {}

    def get(self, url, timeout):
        self.urls.append(url)
        return self.pages.pop(0)


def test_client_paginates_and_keeps_restli_syntax(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    sess = FakeSession([
        FakeResp({}, 429),
        FakeResp({"elements": [{"companyName": "A"}] * 500, "paging": {"total": 501}}),
        FakeResp({"elements": [{"companyName": "B"}], "paging": {"total": 501}}),
    ])
    client = CompanyIntelligenceClient("123", "tok", session=sess)
    rows = client.fetch_window("LAST_30_DAYS")
    assert len(rows) == 501
    assert "filterCriteria=(lookbackWindow:LAST_30_DAYS)" in sess.urls[-1]
    assert "account=urn%3Ali%3AsponsoredAccount%3A123" in sess.urls[-1]
    assert "start=500" in sess.urls[-1]
    assert sess.headers["X-Restli-Protocol-Version"] == "2.0.0"


def test_end_to_end_fixture_run(tmp_path):
    settings = Settings.from_env({"OUTPUT_DIR": str(tmp_path), "RUN_DATE": "2026-12-08"})
    summary = run(settings)
    out = tmp_path / "run_date=2026-12-08"
    assert summary["accounts"] == 120
    assert set(summary["buckets"]) == {"awareness", "mid_funnel", "lower_funnel", "control"}
    segs = json.loads((out / "segments.json").read_text())
    assert sum(s["accounts"] for s in segs) == 120
    lower = (out / "audiences" / "lower_funnel.csv").read_text().splitlines()
    assert lower[0].startswith("companyname,companywebsite")
    assert len(lower) - 1 == summary["buckets"]["lower_funnel"]
    html = (out / "report.html").read_text()
    assert "Sample counts" in html and "Holotable" in html


def test_settings_validation():
    with pytest.raises(ValueError):
        Settings.from_env({"SOURCE": "linkedin"})
    with pytest.raises(ValueError):
        Settings.from_env({"LOOKBACK_WINDOWS": "LAST_90_DAYS"})


# --- BigQuery source ---------------------------------------------------------------------

from bandit_orchestrator.source import bigquery_sql, load_bigquery, normalize_window  # noqa: E402


@pytest.mark.parametrize("raw,expected", [
    ("LAST_30_DAYS", "LAST_30_DAYS"), ("30", "LAST_30_DAYS"), (7, "LAST_7_DAYS"),
    ("last 90 days", "LAST_90_DAYS"), ("90d", "LAST_90_DAYS"), ("45", None), (None, None), ("ALL", None),
])
def test_normalize_window(raw, expected):
    assert normalize_window(raw) == expected


def test_bigquery_sql_filters_and_rejects_bad_table():
    sql = bigquery_sql("proj.ds.COMPANIES_INTELLIGENCE_ACCOUNT_PROD", "123", None, True)
    assert "`proj.ds.COMPANIES_INTELLIGENCE_ACCOUNT_PROD`" in sql
    assert "account_id = @account_id" in sql and "@report_type" not in sql
    for col in ("campaign_id", "campaign_group_id", "ad_set_id", "ad_segments_queried"):
        assert f"NULLIF({col}, '') IS NULL" in sql
    assert "MAX(snapshot_date)" in sql
    assert "campaign_id" not in bigquery_sql("p.d.t", None, None, False)
    with pytest.raises(ValueError):
        bigquery_sql("p.d.t`; DROP TABLE x; --", None, None, True)


class FakeBQ:
    def __init__(self, rows):
        self.rows, self.sql, self.job_config = rows, None, None

    def query(self, sql, job_config=None):
        self.sql, self.job_config = sql, job_config
        return self

    def result(self):
        return iter(self.rows)


def test_load_bigquery_groups_rows_by_window():
    base = {"companySize": "SIZE_1001_TO_5000", "organicEngagements": None, "paidEngagements": 70}
    fake = FakeBQ([
        {**row("A", "HIGH", 70), **base, "lookback_window": "LAST_7_DAYS"},
        {**row("A", "MEDIUM", 60), **base, "paidEngagements": 60, "lookback_window": "30"},
        {**row("A", "LOW", 1), "lookback_window": "LAST_365_DAYS"},  # not requested: ignored
    ])
    raw = load_bigquery("p.d.t", ("LAST_7_DAYS", "LAST_30_DAYS"), account_id="123", client=fake)
    assert [len(raw[w]) for w in ("LAST_7_DAYS", "LAST_30_DAYS")] == [1, 1]
    assert fake.job_config.query_parameters[0].value == "123"
    (acct,) = merge_windows(raw)
    assert build_features(acct).momentum == "SURGING"  # None metrics are read as 0


def test_bigquery_source_needs_table():
    with pytest.raises(ValueError):
        Settings.from_env({"SOURCE": "bigquery"})
    assert Settings.from_env({"SOURCE": "bigquery", "BQ_SOURCE_TABLE": "p.d.t",
                              "CDP_DATASET": "p.cdp"}).bq_account_level_only is True
