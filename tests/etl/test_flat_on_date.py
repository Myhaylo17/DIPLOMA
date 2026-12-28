"""The flat pipeline with ``spread: none``: everything of a row is booked on its own date."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from _ingest import ingest_settings
from _support import REGISTRY
from kpitree.common import db
from kpitree.common.settings import Settings
from kpitree.contracts.ingest import FlatIngest
from kpitree.contracts.worker import GateCounts
from kpitree.etl.flat import FlatDataError, _booked_months, run_flat
from kpitree.metrics.models import Catalog, load_registry
from kpitree.metrics.upload_profile import UploadSpec, build_profile, to_yaml

WS = "ws_0123456789ab"
AMOUNT = {"date": "d", "segment_1": "s", "amount": "a"}


def _publish(tmp_path: Path, text: str, columns: dict[str, str], **spec: Any) -> Settings:
    cfg = ingest_settings(tmp_path)
    choice = UploadSpec(
        workspace_id=WS, name="Test", columns=columns,
        **{"date_format": "ymd", "delimiter": ",", "decimal": ".", "currency": "UAH", **spec},
    )  # fmt: skip
    raw = cfg.workspace_dir(WS) / "raw"
    raw.mkdir(parents=True)
    (raw / "source.csv").write_text(text, encoding="utf-8")
    profile = build_profile(choice, load_registry(REGISTRY))
    cfg.profile_path(WS).write_text(to_yaml(profile), encoding="utf-8")
    assert Catalog.load(REGISTRY, cfg.profile_path(WS)).profile == profile
    return cfg


def _query(cfg: Settings, sql: str) -> list[tuple[Any, ...]]:
    con = db.connect(cfg.analytic_path(WS), read_only=True, settings=cfg)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _run(cfg: Settings, **more: Any) -> None:
    run_flat(WS, cfg.workspace_dir(WS) / "raw" / "source.csv", settings=cfg, **more)


@pytest.mark.parametrize(
    ("first", "last", "monthly", "span"),
    [
        ("2024-01-01", "2024-03-31", False, ("2024-01-01", "2024-04-01")),
        ("2024-01-02", "2024-03-31", False, ("2024-02-01", "2024-04-01")),
        ("2024-01-01", "2024-03-30", False, ("2024-01-01", "2024-03-01")),
        ("2023-12-05", "2024-02-29", False, ("2024-01-01", "2024-03-01")),
        ("2024-01-01", "2024-03-01", True, ("2024-01-01", "2024-04-01")),
        ("2024-11-01", "2024-12-31", False, ("2024-11-01", "2025-01-01")),
        ("2024-01-31", "2024-03-31", True, ("2024-01-01", "2024-04-01")),
    ],
)
def test_complete_months(first: str, last: str, monthly: bool, span: tuple[str, str]) -> None:
    got = _booked_months(date.fromisoformat(first), date.fromisoformat(last), monthly_file=monthly)
    assert got == tuple(map(date.fromisoformat, span))


def test_a_file_with_one_row_per_month_keeps_every_month(tmp_path: Path) -> None:
    cfg = _publish(tmp_path, "d,s,a\n2024-01-01,x,10\n2024-02-01,x,20\n2024-04-01,x,40\n", AMOUNT)
    _run(cfg)
    assert _query(cfg, "SELECT period, revenue FROM gold_kpi_agg WHERE revenue > 0 ORDER BY 1") == [
        (date(2024, 1, 1), Decimal("10.00")),
        (date(2024, 2, 1), Decimal("20.00")),
        (date(2024, 4, 1), Decimal("40.00")),
    ]


def test_a_quantity_is_not_spread_over_days(tmp_path: Path) -> None:
    text = "d,s,q,p\n2024-01-01,x,3,1.5\n2024-01-31,x,2,1.5\n2024-02-29,x,1000,0.01\n"
    text += "2024-02-01,x,1,1\n"
    columns = {"date": "d", "segment_1": "s", "quantity": "q", "unit_price": "p"}
    cfg = _publish(tmp_path, text, columns)
    _run(cfg)
    daily = _query(cfg, "SELECT date, units_sold, revenue FROM gold_kpi_daily ORDER BY 1")
    assert daily == [
        (date(2024, 1, 1), 3, Decimal("4.50")),
        (date(2024, 1, 31), 2, Decimal("3.00")),
        (date(2024, 2, 1), 1, Decimal("1.00")),
        (date(2024, 2, 29), 1000, Decimal("10.00")),
    ]


def test_the_progress_reports_real_points_of_the_run(tmp_path: Path) -> None:
    text = "d,s,a\n2024-01-01,x,1\n2024-01-31,x,\n2024-02-01,x,-5\n2024-02-29,x,2\n2024-02-29,x,2\n"
    cfg = _publish(tmp_path, text, AMOUNT)
    seen: list[tuple[str, GateCounts | None]] = []
    _run(cfg, progress=lambda stage, gate: seen.append((stage, gate)))
    assert [s for s, _ in seen] == [
        "raw", "bronze", "dq_gate", "dq_gate", "silver", "gold", "publish"
    ]  # fmt: skip
    (gate,) = [g for _, g in seen if g is not None]
    assert gate == GateCounts(
        rows_in=5, rows_passed=3, rows_quarantined=2, rows_warned=1, by_rule={"U01": 1, "U04": 1}
    )


def test_the_reason_quotes_the_header_and_the_value_as_written(tmp_path: Path) -> None:
    text = (
        "when,Shop name,Сума\n2024-01-01,x,1\n2024-02-29,x,12 грн\n31.12.2024,x,1\n2024-01-31,x,1\n"
    )
    cfg = _publish(tmp_path, text, {"date": "when", "segment_1": "Shop name", "amount": "Сума"})
    with pytest.raises(FlatDataError) as caught:
        _run(cfg)
    assert caught.value.code == "not_enough_months"
    assert "from 2024-01-01 to 2024-01-31" in caught.value.message
    assert not cfg.analytic_path(WS).exists()


def test_an_unknown_word_of_a_status_is_not_guessed(tmp_path: Path) -> None:
    text = "d,s,a,z\n2024-01-01,x,1, PAID \n2024-01-31,x,1,Скасовано\n2024-02-01,x,1,hm\n"
    text += "2024-02-29,x,1,ok\n"
    cfg = _publish(tmp_path, text, {**AMOUNT, "status": "z"})
    _run(cfg)
    assert _query(cfg, "SELECT sum(bookings_count), sum(cancelled_count) FROM gold_kpi_agg") == [
        (2, 1)
    ]
    assert _query(cfg, "SELECT rule_code FROM quarantine_records") == [("U08",)]


def _section(**change: Any) -> dict[str, Any]:
    base = build_profile(
        UploadSpec(WS, "T", AMOUNT, "ymd", ",", ".", "UAH"), load_registry(REGISTRY)
    ).model_dump(mode="json")["ingest"]
    return {**base, **change}


@pytest.mark.parametrize(
    "change",
    [
        {"unit_price": "a"},  # both a price and an amount
        {"amount": None},  # neither
        {"spread": "daily"},  # an amount cannot be spread over units
        {"lenient": False, "decimal": ","},
    ],
)
def test_a_section_that_makes_no_sense_is_refused(change: dict[str, Any]) -> None:
    FlatIngest.model_validate(_section())
    with pytest.raises(ValidationError):
        FlatIngest.model_validate(_section(**change))


def test_a_monthly_file_may_use_the_last_day(tmp_path: Path) -> None:
    text = "d,s,a\n2024-01-31,x,10\n2024-02-29,x,20\n2024-03-31,x,40\n"
    cfg = _publish(tmp_path, text, AMOUNT)
    result = run_flat(WS, cfg.workspace_dir(WS) / "raw" / "source.csv", settings=cfg)
    assert _query(cfg, "SELECT month(period), revenue FROM gold_kpi_agg ORDER BY 1") == [
        (1, Decimal("10.00")),
        (2, Decimal("20.00")),
        (3, Decimal("40.00")),
    ]
    assert result.notes == ()


def test_what_no_rule_reports_is_said_in_a_note(tmp_path: Path) -> None:
    text = "d,s,a\n2024-01-05,x,1\n2024-01-06,x,1.005\n2024-02-01,x,1\n2024-03-31,x,1\n"
    cfg = _publish(tmp_path, text + "2024-04-02,x,12.3456\n", AMOUNT)
    result = run_flat(WS, cfg.workspace_dir(WS) / "raw" / "source.csv", settings=cfg)
    months, rounded = result.notes
    assert "3 accepted rows of 2024-01 and 2024-04 are in no monthly total" in months
    assert rounded.startswith("2 accepted rows have a value with more than two decimals")
