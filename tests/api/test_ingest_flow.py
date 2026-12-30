"""From a file to a workspace through the API: every file type, the queue, the pages."""

from __future__ import annotations

import gzip
import json
import math
import os
import random
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _auth import as_user
from _ingest import (
    API,
    MAPPING,
    Row,
    csv_bytes,
    error_of,
    explain_path,
    finished,
    ingest_settings,
    json_bytes,
    load,
    loaded,
    nums,
    parquet_bytes,
    revenue,
    rows,
    start,
    uploaded,
)
from kpitree.api.app import create_app
from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.contracts.sample import DEFECTIVE, sample_csv

STAGES = ["raw", "bronze", "dq_gate", "silver", "gold", "publish"]


@pytest.fixture(scope="module")
def cfg(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return ingest_settings(tmp_path_factory.mktemp("ingest"), ingest_max_workspaces=40)


@pytest.fixture(scope="module")
def client(cfg: Settings) -> Iterator[TestClient]:
    with as_user(create_app(cfg)) as c:
        yield c


@pytest.fixture(scope="module")
def sample(client: TestClient) -> dict[str, Any]:
    """The finished job of the sample file, with the mapping the server suggests."""
    response = client.get(f"{API}/ingest/sample")
    assert response.status_code == 200
    return load(client, "sample.csv", response.content, "Sample shop")


def _query(cfg: Settings, workspace: str, sql: str) -> list[tuple[Any, ...]]:
    con = db.connect(cfg.analytic_path(workspace), read_only=True, settings=cfg)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _files() -> dict[str, tuple[str, bytes]]:
    table = rows()
    return {
        "comma": ("a.csv", csv_bytes(table)),
        "semicolon and decimal comma": ("b.csv", csv_bytes(table, delimiter=";", decimal=",")),
        "byte order mark": ("c.csv", csv_bytes(table, bom=True)),
        "tab": ("d.CSV", csv_bytes(table, delimiter="\t")),
        "vertical bar": ("e.csv", csv_bytes(table, delimiter="|")),
        "gzip": ("j.csv.gz", gzip.compress(csv_bytes(table))),
        "gzip in two parts": (
            "k.CSV.GZ",
            gzip.compress(csv_bytes(table)[:99]) + gzip.compress(csv_bytes(table)[99:]),
        ),
        "gzip and decimal comma": (
            "l.csv.gz",
            gzip.compress(csv_bytes(table, delimiter=";", decimal=",")),
        ),
        "parquet": ("f.parquet", parquet_bytes(table)),
        "json lines": ("g.jsonl", json_bytes(table, lines=True)),
        "json lines in .json": ("h.json", json_bytes(table, lines=True)),
        "json array": ("i.json", json_bytes(table, lines=False)),
    }


@pytest.mark.parametrize("kind", list(_files()))
def test_every_file_type_gives_the_same_exact_totals(
    client: TestClient, cfg: Settings, kind: str
) -> None:
    table = rows()
    name, data = _files()[kind]
    up = uploaded(client, name, data)
    assert up["suggested_mapping"] == MAPPING
    assert up["rows"] == len(table)
    assert up["decimal_separator"] == ("," if "decimal comma" in kind else ".")
    assert [c["type"] for c in up["columns"]] == [
        "date", "text", "text", "integer", "number", "text"
    ]  # fmt: skip
    assert len(up["preview"]) == 5 and up["preview"][1][2] == "Київ"
    response = start(client, up, f"Totals {kind}")
    assert response.status_code == 202, response.text
    job = finished(client, response.json()["job_id"])
    assert job["status"] == "succeeded", job["error"]
    ws = job["workspace_id"]
    monthly = _query(cfg, ws, "SELECT period, sum(revenue) FROM gold_kpi_agg GROUP BY 1 ORDER BY 1")
    assert monthly == [(date(2024, m, 1), revenue(table, 2024, m)) for m in (1, 2, 3)]
    kpis = client.get(f"{API}/overview", params={"profile": ws}).json()["kpis"]
    values = {k["id"]: k["comparison"]["value"] for k in kpis}
    assert values["revenue"] == pytest.approx(float(revenue(table, 2024, 3)), abs=1e-9)


def test_an_amount_is_booked_to_the_cent(client: TestClient, cfg: Settings) -> None:
    """Amounts whose price per unit cannot be written with two digits."""
    table = [
        (date(2024, m, d), f"P{i}", 3, Decimal(1000 + 7 * i + m) / 100)
        for m, last in ((1, 31), (2, 29))
        for d in (1, last)
        for i in range(5)
    ]
    data = csv_bytes(table, ("when date", "product", "qty", "total amount"))
    ws = loaded(client, "amounts.csv", data)
    (total,) = _query(cfg, ws, "SELECT sum(revenue) FROM gold_kpi_agg")
    assert total[0] == sum(r[3] for r in table)


def test_without_a_quantity_a_row_is_one_unit(client: TestClient, cfg: Settings) -> None:
    table = [(date(2024, m, d), "x" if d > 1 else "y", Decimal("2.50")) for m, d in
             ((1, 1), (1, 31), (2, 1), (2, 29))]  # fmt: skip
    ws = loaded(client, "one.csv", csv_bytes(table, ("date", "product", "price")))
    assert _query(cfg, ws, "SELECT sum(units_sold), sum(revenue) FROM gold_kpi_agg") == [
        (4, Decimal("10.00"))
    ]


def test_the_sample_is_mapped_completely_and_opens_the_simulator(
    client: TestClient, sample: dict[str, Any]
) -> None:
    text = sample_csv()
    assert len(text.encode()) < 100_000
    assert sample["status"] == "succeeded" and sample["notes"] == []
    assert sample["rows_quarantined"] == len(DEFECTIVE) and sample["rows_warned"] == 1
    assert sample["rows_in"] == text.count("\n") - 1
    assert sample["rows_in"] == sample["rows_passed"] + sample["rows_quarantined"]
    assert sum(r["rows"] for r in sample["quarantined_by_rule"]) == len(DEFECTIVE)
    assert [s["id"] for s in sample["stages"]] == STAGES
    assert {s["status"] for s in sample["stages"]} == {"done"}
    meta = client.get(f"{API}/meta/schema", params={"profile": sample["workspace_id"]}).json()
    assert meta["capabilities"]["whatif"] is True
    assert meta["profile"]["data_label"] == "Uploaded data"
    assert [d["label"] for d in meta["dimensions"]] == ["product", "region"]
    assert [lv["id"] for lv in meta["whatif"]["levers"]] == ["price", "demand"]
    assert [p["id"] for p in meta["profiles"]] == []  # built-in profiles only, none published


def test_the_simulator_warns_about_observed_prices(
    client: TestClient, sample: dict[str, Any]
) -> None:
    where = {"profile": sample["workspace_id"]}
    body = {"levers": {"price": {"*": 0.1}}}
    out = client.post(f"{API}/whatif/simulate", params=where, json=body).json()
    assert "observed_prices" in [n["code"] for n in out["notices"]]
    off = client.post(
        f"{API}/whatif/simulate", params=where, json={**body, "use_elasticity": False}
    ).json()
    assert "observed_prices" not in [n["code"] for n in off["notices"]]


# ---- every page ------------------------------------------------------------------------------

PAGES: list[tuple[str, str, dict[str, Any] | None, int]] = [
    ("GET", "/health", None, 200),
    ("GET", "/meta/schema", None, 200),
    ("GET", "/overview", None, 200),
    ("GET", "/decomposition", None, 200),
    ("GET", "/decomposition/compare", None, 200),
    ("GET", "/decomposition/bridge", None, 200),
    ("GET", "/decomposition/concentration", None, 200),
    ("GET", "/whatif/backtest", None, 200),
    ("GET", "/whatif/scenarios", None, 200),
    ("GET", "/audit/pit", None, 422),  # one price per row: nothing to audit
    ("GET", "/audit/release-diff", None, 200),
    ("GET", "/quality/summary", None, 200),
    ("GET", "/quality/quarantine", None, 200),
    ("GET", "/lineage", None, 200),
    ("GET", "/lineage/blast-radius", None, 200),
    ("GET", "/benchmarks", None, 200),
    (
        "POST",
        "/whatif/simulate",
        {"levers": {"price": {"*": 0.1}, "demand": {"Alpha": -0.05}}},
        200,
    ),
    ("POST", "/whatif/scenarios", {"name": "A", "levers": {"price": {"*": 0.1}}}, 201),
    (
        "POST",
        "/whatif/surface",
        {"x": {"lever": "price", "key": "*"}, "y": {"lever": "demand", "key": "*"}},
        200,
    ),
    ("POST", "/whatif/goal-seek", {"lever": "price", "key": "*", "target_delta_pct": 0.01}, 200),
]
OTHER_DOMAIN = ("rental", "rented day", "rented-day", "vehicle", "fleet", "branch", "tariff")
OTHER_DOMAIN += ("hotel", "guest", "room", "kept booking", "each booking")


@pytest.mark.parametrize(("method", "path", "body", "status"), PAGES, ids=[p[1] for p in PAGES])
def test_every_page_works_for_a_workspace_and_explains_its_numbers(
    client: TestClient,
    sample: dict[str, Any],
    method: str,
    path: str,
    body: dict[str, Any] | None,
    status: int,
) -> None:
    where = {"profile": sample["workspace_id"]}
    response = client.request(method, f"{API}{path}", params=where, json=body)
    assert response.status_code == status, response.text
    answer = response.json()
    if status == 422:
        assert error_of(response, 422)["code"] == "capability_disabled"
        return
    found = list(nums(answer))
    for num in found[:: max(1, len(found) // 12)]:
        explained = client.get(explain_path(num["explain_key"]))
        assert explained.status_code == 200, (num["explain_key"], explained.text)
        out = explained.json()
        assert out["value"] == pytest.approx(num["value"], rel=1e-9, abs=1e-9), num["explain_key"]
        assert not [w for w in ("rented0", "rented ") if w in out["formula"]], out["formula"]
    if path == "/health":  # names the built-in profiles
        answer.pop("profiles")
    answer.pop("profile_yaml", None)  # the file verbatim, with the ids of the registry
    text = json.dumps(answer, ensure_ascii=False).lower()
    assert [w for w in OTHER_DOMAIN if w in text] == []


def test_no_experiment_of_another_data_set_is_shown(
    client: TestClient, sample: dict[str, Any]
) -> None:
    out = client.get(f"{API}/benchmarks", params={"profile": sample["workspace_id"]}).json()
    assert [e["id"] for e in out["experiments"]] == ["e3"]


def test_the_value_of_rejected_rows_is_read_with_the_decimal_comma(client: TestClient) -> None:
    table: list[Row] = [
        *rows(),
        (date(2024, 2, 10), "Tea", "North", 2, Decimal("1234.50"), "lost"),
    ]
    data = csv_bytes(table, delimiter=";", decimal=",").replace(b"1234,50", b"1 234,50")
    ws = loaded(client, "comma value.csv", data)
    quality = client.get(f"{API}/quality/summary", params={"profile": ws}).json()
    assert quality["materiality"]["total"]["value"]["value"] == pytest.approx(2469.0)


@pytest.mark.slow
def test_a_large_file_fits_in_the_memory_of_a_small_worker(
    tmp_path: Path,
) -> None:
    """About 25 MB and 780,000 rows with a DuckDB limit of 256 MB and two threads."""
    cfg = ingest_settings(tmp_path, ingest_memory_limit="256MB", ingest_threads=2)
    lines, cents, first = [], 0, date(2022, 1, 1)
    for i in range(780_000):
        price, quantity = 100 + i * 7919 % 9900, 1 + i % 9
        cents += price * quantity
        day = first + timedelta(days=i * 31 % 1096)
        lines.append(f"{day},Product {i % 8},R{i % 5},{quantity},{price / 100:.2f}")
    data = ("date,product,region,quantity,price\n" + "\n".join(lines)).encode()
    assert len(data) > 24_000_000
    with as_user(create_app(cfg)) as client:
        ws = loaded(client, "large.csv", data)
    assert _query(cfg, ws, "SELECT sum(revenue) FROM gold_kpi_agg") == [(Decimal(cents) / 100,)]
    assert _query(cfg, ws, "SELECT count(DISTINCT period) FROM gold_kpi_agg") == [(36,)]


# ---- What-If off -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("months", "constant", "words"),
    [(3, False, "3 complete months"), (14, True, "prices hardly change")],
)
def test_the_simulator_is_off_with_a_reason(
    client: TestClient, months: int, constant: bool, words: str
) -> None:
    table = [(*r[:4], Decimal("9.90") if constant else r[4], r[5]) for r in rows(months)]
    job = load(client, f"off {months}.csv", csv_bytes(table))
    assert job["status"] == "succeeded", job["error"]
    (note,) = job["notes"]
    assert note.startswith("What-If is not available: ") and words in note
    where = {"profile": job["workspace_id"]}
    caps = client.get(f"{API}/meta/schema", params=where).json()["capabilities"]
    assert (caps["whatif"], caps["whatif_note"]) == (False, note)
    for call in (
        client.post(f"{API}/whatif/simulate", params=where, json={}),
        client.get(f"{API}/whatif/backtest", params=where),
    ):
        assert error_of(call, 422)["code"] == "capability_disabled"
    assert client.get(f"{API}/overview", params=where).status_code == 200


@pytest.mark.parametrize("groups", [2, 4])
def test_one_segment_column_gives_a_simulator_that_works(client: TestClient, groups: int) -> None:
    """With one segment per group the usual standard errors are zero or not a number."""
    rng = random.Random(groups)
    table = []
    for m in range(24):
        for g in range(groups):
            move = rng.gauss(0, 0.05)
            quantity = round(200 * math.exp(-1.3 * move + rng.gauss(0, 0.05)))
            price = Decimal(round(2000 * (g + 1) * math.exp(move))) / 100
            table.append((date(2023 + m // 12, m % 12 + 1, 1), f"S{g}", quantity, price))
    header = ("date", "product", "quantity", "price")
    job = load(client, f"thin {groups}.csv", csv_bytes(table, header))
    assert (job["status"], job["notes"]) == ("succeeded", [])
    where = {"profile": job["workspace_id"]}
    backtest = client.get(f"{API}/whatif/backtest", params=where)
    assert backtest.status_code == 200, backtest.text
    assert backtest.json()["status"] == "ok"
    assert "capacity" not in backtest.text.lower()  # an upload has none
    simulated = client.post(f"{API}/whatif/simulate", params=where, json={})
    errors = [e["std_error"]["value"] for e in simulated.json()["elasticity"]]
    assert len(errors) == groups and min(errors) > 0.01
    client.delete(f"{API}/workspaces/{job['workspace_id']}")


def test_rows_outside_the_complete_months_are_reported(client: TestClient) -> None:
    table = [r for r in rows(4) if r[0] != date(2024, 1, 1)]
    job = load(client, "late start.csv", csv_bytes(table))
    assert job["status"] == "succeeded", job["error"]
    assert "4 accepted rows of 2024-01 are in no monthly total" in job["notes"][0]
    # The note is gone with the wizard; the schema of the workspace says it on every page.
    schema = client.get(f"{API}/meta/schema", params={"profile": job["workspace_id"]}).json()
    assert schema["data_span"]["left_out_months"] == [
        {"month": "2024-01-01", "first_day": "2024-01-31", "last_day": "2024-01-31", "rows": 4}
    ]
    client.delete(f"{API}/workspaces/{job['workspace_id']}")


def test_unreadable_amounts_of_the_first_day_do_not_remove_the_month(client: TestClient) -> None:
    """Audit BE-1, as the page asks for it: January was "outside the data"."""
    table: list[tuple[object, ...]] = [
        (*r[:4], "n/a" if r[0] == date(2024, 1, 1) else r[4], r[5]) for r in rows(12)
    ]
    job = load(client, "unreadable start.csv", csv_bytes(table))
    assert (job["status"], job["rows_quarantined"]) == ("succeeded", 4), job["error"]
    assert not any("monthly total" in note for note in job["notes"])
    where = {"profile": job["workspace_id"]}
    span = client.get(f"{API}/meta/schema", params=where).json()["data_span"]
    assert (span["first_month"], span["left_out_months"]) == ("2024-01-01", [])
    months = {
        "base_from": "2024-01-01",
        "base_to": "2024-02-01",
        "period_from": "2024-02-01",
        "period_to": "2024-03-01",
    }
    overview = client.get(f"{API}/overview", params=where | months)
    assert overview.status_code == 200, overview.text
    left = [r for r in rows(12) if r[0] == date(2024, 1, 31)]
    base = overview.json()["kpis"][0]["base"]["value"]
    assert base == pytest.approx(float(revenue(left, 2024, 1)))
    client.delete(f"{API}/workspaces/{job['workspace_id']}")


# ---- queue -----------------------------------------------------------------------------------


def test_two_jobs_run_one_after_the_other(client: TestClient, cfg: Settings) -> None:
    ups = [uploaded(client, f"q{i}.csv", csv_bytes(rows())) for i in (1, 2)]
    first, second = (start(client, u).json() for u in ups)
    ids = [j["job_id"] for j in (first, second)]
    seen = []
    # One query sees both jobs at the same moment; two requests would not.
    with closing(sqlite3.connect(cfg.app_state_db)) as con:
        while not seen or seen[-1][1] not in ("succeeded", "failed"):
            sql = "SELECT job_id, status FROM ingest_jobs WHERE job_id IN (?, ?)"
            states = dict(con.execute(sql, ids).fetchall())
            seen.append((states[ids[0]], states[ids[1]]))
    a, b = (client.get(f"{API}/ingest/jobs/{i}").json() for i in ids)
    assert (a["status"], b["status"]) == ("succeeded", "succeeded")
    assert ("running", "running") not in seen
    assert ("running", "queued") in seen
    assert a["finished_at"] <= b["finished_at"]


def test_the_stages_move_forward_and_the_counts_come_with_the_gate(client: TestClient) -> None:
    up = uploaded(client, "stages.csv", csv_bytes(rows()))
    job_id = start(client, up).json()["job_id"]
    reached = []
    while True:
        job = client.get(f"{API}/ingest/jobs/{job_id}").json()
        states = [s["status"] for s in job["stages"]]
        done = states.count("done")
        assert states[:done] == ["done"] * done, states
        if job["status"] == "queued":
            assert job["stage"] is None and set(states) == {"pending"}
        if job["status"] == "running":
            assert states[done] == "running" and set(states[done + 1 :]) <= {"pending"}
            assert STAGES[done] == job["stage"]
        assert (job["rows_in"] is not None) or done <= 2
        reached.append(done)
        if job["status"] in ("succeeded", "failed"):
            break
    assert reached == sorted(reached) and done == 6


def test_a_failed_job_leaves_the_upload_for_another_try(client: TestClient, cfg: Settings) -> None:
    table = [(*r[:5], "completed", f"{'n/a' if i else 'x'}") for i, r in enumerate(rows())]
    up = uploaded(client, "retry.csv", csv_bytes(table, (*MAPPING.values(), "note")))
    # The price as text of the wrong kind cannot be mapped; a status nobody knows can.
    wrong = {**MAPPING, "status": "note"}
    response = start(client, up, "Second try", wrong)
    assert response.status_code == 202, response.text
    job = finished(client, response.json()["job_id"])
    assert job["status"] == "failed" and job["error"]["code"] == "no_valid_rows"
    states = {s["id"]: s["status"] for s in job["stages"]}
    assert states == {
        "raw": "done", "bronze": "done", "dq_gate": "done",
        "silver": "failed", "gold": "pending", "publish": "pending",
    }  # fmt: skip
    assert job["rows_quarantined"] == job["rows_in"] == len(table)
    assert [r["code"] for r in job["quarantined_by_rule"]] == ["U08"]
    assert not cfg.workspace_dir(job["workspace_id"]).exists()
    again = start(client, up, "Second try", MAPPING)  # the same file and the same name
    assert again.status_code == 202, again.text
    assert finished(client, again.json()["job_id"])["status"] == "succeeded"
    assert not (cfg.uploads_dir / up["upload_id"]).exists()  # removed after a success
    assert error_of(start(client, up, "Third", MAPPING), 404)["code"] == "unknown_upload"


def test_no_file_of_a_workspace_stays_open(
    client: TestClient, cfg: Settings, sample: dict[str, Any], tmp_path: Path
) -> None:
    ws = sample["workspace_id"]
    for path in ("/overview", "/whatif/backtest", "/quality/summary"):
        assert client.get(f"{API}{path}", params={"profile": ws}).status_code == 200
    target = cfg.analytic_path(ws)
    copy = target.with_name("copy")
    shutil.copyfile(target, copy)
    os.replace(copy, target)  # fails on Windows while a reader has the file open
    left = sorted(p.name for p in cfg.workspace_dir(ws).iterdir())
    assert left == ["analytic.duckdb", "profile.yaml"]  # neither the raw file nor a layer


def test_the_published_file_holds_the_served_tables_and_no_empty_space(
    client: TestClient, cfg: Settings, sample: dict[str, Any]
) -> None:
    ws = sample["workspace_id"]
    tables = _query(cfg, ws, "SELECT table_name FROM duckdb_tables() ORDER BY 1")
    assert [t for (t,) in tables] == [
        "dq_alerts", "dq_batch_summary", "dq_warnings", "etl_meta", "gold_kpi_agg",
        "gold_kpi_daily", "quarantine_records",
    ]  # fmt: skip
    ((free,),) = _query(cfg, ws, "SELECT free_blocks FROM pragma_database_size()")
    assert free == 0


def test_an_upload_keeps_the_text_copy_only(client: TestClient, cfg: Settings) -> None:
    up = uploaded(client, "packed.csv.gz", gzip.compress(csv_bytes(rows())))
    assert (up["format"], up["delimiter"], up["suggested_name"]) == ("csv_gz", ",", "packed")
    left = sorted(p.name for p in (cfg.uploads_dir / up["upload_id"]).iterdir())
    assert left == ["owner", "source.csv", "upload.json"]


def test_a_file_system_without_hard_links_gets_a_copy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise OSError("no hard links here")

    monkeypatch.setattr("kpitree.api.ingest_service.os.link", refuse)
    loaded(client, "copied.csv", csv_bytes(rows()))


def test_the_limits_are_those_of_the_server(client: TestClient, cfg: Settings) -> None:
    out = client.get(f"{API}/ingest/limits").json()
    assert out["max_bytes"] == 2048 * 2**20 == cfg.ingest_max_bytes
    assert (out["max_rows"], out["timeout_seconds"]) == (15_000_000, 600)
    assert out["extensions"] == [f["extension"] for f in out["formats"]]
    assert {f["extension"] for f in out["formats"] if f["compact"]} == {".parquet", ".csv.gz"}
    assert out["compact_from_rows"] == 2_000_000
    assert uploaded(client, "limits.csv", csv_bytes(rows()))["limits"] == out
