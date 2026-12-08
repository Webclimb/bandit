import datetime as dt

import pytest

from bandit_orchestrator import cdp as cdp_mod
from bandit_orchestrator.cdp import ACCOUNTS, DECISION_LOG, RUNS, SEGMENTS, CdpStore, merge_sql
from bandit_orchestrator.config import Settings
from bandit_orchestrator.main import run


class Job:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def result(self):
        return iter(self.rows)


class FakeBQ:
    """Records every call; `accounts` returns whatever the previous MERGE would have produced."""

    def __init__(self, accounts=()):
        self.accounts = list(accounts)
        self.created, self.loads, self.queries = [], [], []

    def create_dataset(self, ds, exists_ok):
        self.created.append(ds.dataset_id)

    def create_table(self, table, exists_ok):
        self.created.append(table.table_id)

    def query(self, sql, job_config=None):
        self.queries.append(sql)
        return Job(self.accounts if "FROM `p.cdp.accounts`" in sql else [])

    def load_table_from_json(self, rows, table, job_config=None):
        self.loads.append((table.split(".")[-1], list(rows), job_config))
        return Job()


def names(fields):
    return {f[0] for f in fields}


def settings(tmp_path, **extra):
    env = {"OUTPUT_DIR": str(tmp_path), "RUN_DATE": "2026-12-14", "CDP_DATASET": "p.cdp", **extra}
    return Settings.from_env(env)


def test_cdp_is_required_for_real_sources_and_optional_for_fixture():
    with pytest.raises(ValueError, match="CDP_DATASET"):
        Settings.from_env({"SOURCE": "bigquery", "BQ_SOURCE_TABLE": "p.d.t"})
    assert Settings.from_env({"SOURCE": "bigquery", "BQ_SOURCE_TABLE": "p.d.t", "CDP_ENABLED": "false"}).cdp_enabled is False
    assert Settings.from_env({}).cdp_enabled is False
    assert Settings.from_env({"CDP_DATASET": "p.cdp"}).cdp_enabled is True
    assert Settings.from_env({"BQ_DATASET": "p.cdp"}).cdp_dataset == "p.cdp"  # old name still works


def test_run_writes_every_table_in_order_and_rows_match_schemas(tmp_path):
    fake = FakeBQ()
    summary = run(settings(tmp_path), cdp=CdpStore("p.cdp", client=fake))
    assert {"runs", "decision_log", "segments", "accounts"} <= set(fake.created)
    assert [t for t, _, _ in fake.loads] == ["decision_log", "segments", "runs"]  # runs last = complete runs only
    assert any(q.lstrip().startswith("MERGE `p.cdp.accounts`") for q in fake.queries)

    decisions = fake.loads[0][1]
    assert len(decisions) == summary["accounts"] == 120
    assert set(decisions[0]) == names(DECISION_LOG)
    assert all(r["reason"] and r["rule_id"] and r["run_id"] == summary["run_id"] for r in decisions)
    assert all(r["previous_bucket"] is None and r["bucket_since"] == "2026-12-14" for r in decisions)
    assert set(fake.loads[1][1][0]) == names(SEGMENTS)
    (run_row,) = fake.loads[2][1]
    assert set(run_row) <= names(RUNS)
    required = {n for n, _, mode, _ in RUNS if mode == "REQUIRED"}
    assert required <= {k for k, v in run_row.items() if v is not None}
    assert run_row["status"] == "succeeded" and run_row["rules_sha256"] and '"rules"' in run_row["rules_json"]
    assert run_row["accounts_control"] + sum(run_row[f"accounts_{b}"] for b in ("awareness", "mid_funnel", "lower_funnel")) == 120


def test_second_run_reads_history_from_accounts(tmp_path):
    first = FakeBQ()
    run(settings(tmp_path, RUN_DATE="2026-12-07"), cdp=CdpStore("p.cdp", client=first))
    prev = first.loads[0][1]
    same, moved = prev[0], prev[1]
    other = "awareness" if moved["bucket"] != "awareness" else "mid_funnel"
    accounts = [
        {"company_key": same["company_key"], "current_bucket": same["bucket"],
         "bucket_since": dt.date(2026, 11, 30), "last_seen_date": dt.date(2026, 12, 7)},
        {"company_key": moved["company_key"], "current_bucket": other,
         "bucket_since": dt.date(2026, 11, 30), "last_seen_date": dt.date(2026, 12, 7)},
    ]
    second = FakeBQ(accounts)
    summary = run(settings(tmp_path), cdp=CdpStore("p.cdp", client=second))
    rows = {r["company_key"]: r for r in second.loads[0][1]}
    assert rows[same["company_key"]]["bucket_since"] == "2026-11-30"
    assert rows[same["company_key"]]["bucket_changed"] is False
    assert rows[moved["company_key"]]["previous_bucket"] == other
    assert rows[moved["company_key"]]["bucket_changed"] is True
    assert rows[moved["company_key"]]["bucket_since"] == "2026-12-14"
    assert summary["changed"] == 1


def test_failed_run_is_recorded(tmp_path, monkeypatch):
    fake = FakeBQ()
    monkeypatch.setattr("bandit_orchestrator.main.build_features", lambda a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        run(settings(tmp_path), cdp=CdpStore("p.cdp", client=fake))
    (table, (row,), _), = fake.loads
    assert table == "runs" and row["status"] == "failed" and "ZeroDivisionError" in row["error"]


def test_merge_sql_covers_every_profile_column_and_rejects_bad_dataset():
    sql = merge_sql("p.cdp")
    for col in names(ACCOUNTS):
        assert col in sql
    assert "first_seen_date" not in sql.split("WHEN MATCHED")[1].split("WHEN NOT MATCHED")[0]
    with pytest.raises(ValueError):
        CdpStore("p.cdp`; DROP", client=FakeBQ())


def test_decision_columns_are_typed_like_the_schema(tmp_path):
    fake = FakeBQ()
    run(settings(tmp_path), cdp=CdpStore("p.cdp", client=fake))
    py = {"STRING": str, "DATE": str, "FLOAT": (float, int), "BOOLEAN": bool, "INTEGER": int}
    for row in fake.loads[0][1][:20]:
        for name, typ, mode, _ in DECISION_LOG:
            value = row[name]
            if value is None:
                assert mode != "REQUIRED", name
            else:
                assert isinstance(value, py[typ]), (name, value)
    assert cdp_mod.TABLES["accounts"][1] is None  # profile table is not partitioned
