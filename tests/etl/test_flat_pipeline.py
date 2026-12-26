"""The flat-file ETL on the hand-written fixture ``tests/fixtures/flat_bookings.csv``.

The expected numbers are added up by hand from the 25 rows of the file. Arrivals run from
2016-04-10 to 2016-07-10, so May and June are complete; April and July are not.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, make_settings
from kpitree.common import db
from kpitree.common.errors import ConfigError, ContractError
from kpitree.common.settings import Settings
from kpitree.contracts.ingest import CancelFlag, Condition, FlatIngest
from kpitree.etl.flat import (
    FlatResult,
    _complete_months,
    _load_source,
    load_ingest,
    run_flat,
)

Flat = tuple[Settings, FlatResult]


def _settings(root: Path) -> Settings:
    return make_settings(root).model_copy(update={"profiles_dir": PROFILES})


def _rows(flat: Flat, sql: str) -> list[tuple[object, ...]]:
    settings, result = flat
    con = db.connect(result.database, read_only=True, settings=settings)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_every_row_is_accounted_for(two_profiles: Flat) -> None:
    _, r = two_profiles
    assert (r.rows_in, r.rows_quarantined, r.rows_warned) == (25, 5, 4)
    assert r.by_rule == {f"H0{i}": 1 for i in range(1, 10)}
    assert (r.first_date, r.as_of) == (date(2016, 4, 10), date(2016, 7, 10))
    assert _rows(two_profiles, "SELECT rows_in, rows_ok, rows_warned FROM dq_batch_summary") == [
        (25, 20, 4)
    ]


@pytest.mark.parametrize("first", [date(2016, 5, 1), date(2016, 5, 17)])
def test_the_month_of_the_first_arrival_is_never_complete(first: date) -> None:
    # Stays that began before the file would have had nights in it, even when it starts on day 1.
    assert _complete_months(first, date(2016, 7, 31)) == (date(2016, 6, 1), date(2016, 8, 1))


def test_the_booking_date_is_the_arrival_minus_the_lead_time(two_profiles: Flat) -> None:
    settings, r = two_profiles
    files = settings.data_dir / "silver" / FLAT_PROFILE
    con = db.connect(r.database, read_only=True, settings=settings)
    try:
        got = con.execute(
            "SELECT extract_seq, start_date, booked_date FROM read_parquet($files) "
            "WHERE extract_seq IN (1, 12) ORDER BY extract_seq",
            {"files": (files / "**" / "silver_bookings*.parquet").as_posix()},
        ).fetchall()
    finally:
        con.close()
    assert got == [
        (1, date(2016, 5, 1), date(2016, 4, 21)),
        (12, date(2016, 6, 25), date(2016, 6, 14)),
    ]


def test_each_error_rule_claims_its_row(two_profiles: Flat) -> None:
    got = _rows(
        two_profiles, "SELECT extract_seq, rule_code FROM quarantine_records ORDER BY extract_seq"
    )
    assert got == [(13, "H03"), (14, "H04"), (15, "H05"), (20, "H01"), (21, "H02")]
    reasons = dict(_rows(two_profiles, "SELECT rule_code, reason FROM quarantine_records"))
    assert reasons["H03"] == "Negative daily rate: unit_price=-5.00"
    assert "arrival_date_month=February" in str(reasons["H02"])
    # The raw record is kept, including columns the pipeline does not read.
    payload = _rows(two_profiles, "SELECT raw_payload FROM quarantine_records LIMIT 1")[0][0]
    assert '"lead_time":"10"' in str(payload)


def test_warnings_keep_their_rows(two_profiles: Flat) -> None:
    got = _rows(two_profiles, "SELECT extract_seq, rule_code FROM dq_warnings ORDER BY extract_seq")
    # Row 11 copies row 10; row 12 differs only in a column nothing reads, so it is no copy.
    # Row 18 is a cancelled stay at a zero rate, which H07 leaves alone.
    assert got == [(11, "H09"), (16, "H06"), (17, "H07"), (19, "H08")]


def test_monthly_gold_holds_complete_months_and_exact_money(two_profiles: Flat) -> None:
    got = _rows(
        two_profiles,
        "SELECT period, hotel, room_type, units_sold, bookings_count, cancelled_count, revenue "
        "FROM gold_kpi_agg ORDER BY period, hotel, room_type",
    )
    may, june = date(2016, 5, 1), date(2016, 6, 1)
    assert got == [
        (may, "City Hotel", "A", 5, 2, 1, Decimal("470.00")),
        (may, "City Hotel", "B", 2, 1, 0, Decimal("160.00")),
        (may, "Resort Hotel", "D", 7, 1, 0, Decimal("843.50")),
        (june, "City Hotel", "A", 7, 6, 1, Decimal("735.00")),
        # A stay that started on 30 May: two of its four nights fall into June.
        (june, "City Hotel", "B", 2, 0, 0, Decimal("160.00")),
        (june, "Resort Hotel", "D", 6, 3, 1, Decimal("590.00")),
        (june, "Resort Hotel", "E", 1, 1, 0, Decimal("200.00")),
    ]
    # Nothing after the last arrival, although the stay that starts then has two more nights.
    assert _rows(two_profiles, 'SELECT max("date") FROM gold_kpi_daily') == [(date(2016, 7, 10),)]


def test_the_published_file_holds_no_working_tables(two_profiles: Flat) -> None:
    names = {r[0] for r in _rows(two_profiles, "SELECT table_name FROM duckdb_tables()")}
    assert names == {
        "gold_kpi_daily",
        "gold_kpi_agg",
        "quarantine_records",
        "dq_warnings",
        "dq_alerts",
        "dq_batch_summary",
        "etl_meta",
    }


def test_a_second_run_of_the_same_file_has_the_same_content(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    first = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    again = run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    assert first.content_hash == again.content_hash
    assert first.run_id == again.run_id == f"{FLAT_PROFILE}-{first.source_sha256[:8]}"


def test_a_database_of_another_data_set_is_not_replaced(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    target = settings.analytic_path(FLAT_PROFILE)
    target.parent.mkdir(parents=True)
    with duckdb.connect(str(target)) as con:
        con.execute("CREATE TABLE etl_meta AS SELECT 'run_id' AS key, 'S-1' AS value")
    before = target.read_bytes()
    with pytest.raises(ConfigError, match="another data set"):
        run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings)
    assert target.read_bytes() == before


def test_a_file_without_a_needed_column_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "short.csv"
    source.write_text("hotel,adr\nCity Hotel,10\n", encoding="utf-8")
    with pytest.raises(ContractError, match="lacks columns"):
        run_flat(FLAT_PROFILE, source, settings=_settings(tmp_path))
    assert not _settings(tmp_path).analytic_path(FLAT_PROFILE).exists()


@pytest.mark.parametrize("profile", ["car_rental", "../secrets", "nope"])
def test_only_flat_profiles_can_be_loaded(tmp_path: Path, profile: str) -> None:
    with pytest.raises(ConfigError):
        load_ingest(_settings(tmp_path), profile)


# ---- files that look right but are not (audit H6 and H7) ----------------------------------------


def _with_rows(tmp_path: Path, *rows: str) -> Flat:
    """The fixture with more rows, loaded into its own database."""
    source = tmp_path / "bookings.csv"
    source.write_text(
        FLAT_CSV.read_text(encoding="utf-8").rstrip("\n") + "\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    settings = _settings(tmp_path)
    return settings, run_flat(FLAT_PROFILE, source, settings=settings)


def _months(flat: Flat) -> dict[object, object]:
    return dict(
        _rows(flat, "SELECT period, sum(revenue) FROM gold_kpi_agg GROUP BY period ORDER BY period")
    )


COMPLETE = {date(2016, 5, 1): Decimal("1473.50"), date(2016, 6, 1): Decimal("1685.00")}


@pytest.mark.parametrize("flag", ["1", " 1 ", "true", "1.0", "yes", "2"])
def test_a_cancelled_stay_never_counts_as_sold(tmp_path: Path, flag: str) -> None:
    flat = _with_rows(tmp_path, f"City Hotel,{flag},10,2016,May,14,0,2,2,0,0,A,500.00")
    assert _months(flat) == COMPLETE
    known = flag.strip() == "1"
    rejected = _rows(flat, "SELECT rule_code, reason FROM quarantine_records WHERE extract_seq=26")
    assert [code for code, _ in rejected] == ([] if known else ["H01"])
    if not known:  # the reason shows what was received
        assert f"is_canceled={flag}" in str(rejected[0][1])


def test_a_kept_stay_is_recognised_with_spaces_around_its_flag(tmp_path: Path) -> None:
    flat = _with_rows(tmp_path, "City Hotel, 0 ,10,2016,May,14,0,2,2,0,0,A,500.00")
    assert _months(flat)[date(2016, 5, 1)] == Decimal("2473.50")


@pytest.mark.parametrize("year", ["2061", "16", "1916", "2018"])
def test_a_mistyped_year_does_not_complete_a_month(tmp_path: Path, year: str) -> None:
    flat = _with_rows(tmp_path, f"City Hotel,0,10,{year},May,14,0,2,2,0,0,A,500.00")
    # April and July 2016 are incomplete in the file and must stay out.
    assert _months(flat) == COMPLETE
    assert (flat[1].first_date, flat[1].as_of) == (date(2016, 4, 10), date(2016, 7, 10))
    assert _rows(flat, "SELECT rule_code FROM quarantine_records WHERE extract_seq = 26") == [
        ("H10",)
    ]


@pytest.mark.parametrize("day", ["2015,July,1", "2017,August,31"])
def test_the_first_and_the_last_plausible_arrival_are_kept(tmp_path: Path, day: str) -> None:
    flat = _with_rows(tmp_path, f"City Hotel,0,10,{day},0,2,2,0,0,A,500.00")
    assert flat[1].rows_quarantined == 5


@pytest.mark.parametrize(
    "condition",
    [
        {"fields": ["event_date"], "op": "outside"},
        {"fields": ["event_date"], "op": "outside", "range": ["2017-08-31", "2015-07-01"]},
        {"fields": ["event_date"], "op": "outside", "range": ["2015-07-01"]},
        {"fields": ["units"], "op": "outside", "range": ["2015-07-01", "2017-08-31"]},
        {"fields": ["event_date"], "op": "lt", "value": 5},
        {"fields": ["units"], "op": "lt", "value": 5, "range": ["2015-07-01", "2017-08-31"]},
    ],
)
def test_a_date_condition_needs_a_date_and_a_range(condition: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        Condition.model_validate(condition)


def test_a_cancel_flag_needs_two_different_values() -> None:
    with pytest.raises(ValueError, match="both"):
        CancelFlag.model_validate({"column": "c", "cancelled": ["1"], "kept": ["1", "0"]})


def _ingest(**update: object) -> FlatIngest:
    section = load_ingest(Settings(profiles_dir=PROFILES), FLAT_PROFILE).model_dump()
    return FlatIngest.model_validate(section | update)


def _hotels(source: Path, ingest: FlatIngest) -> dict[object, object]:
    con = duckdb.connect()
    try:
        _load_source(con, ingest, source)
        return dict(con.execute("SELECT hotel, count(*) FROM src_rows GROUP BY ALL").fetchall())
    finally:
        con.close()


# Far more rows than the CSV reader looks at when it guesses the quote character.
MANY = 30_000


@pytest.mark.parametrize(
    ("late", "name"),
    [
        ('"City Hotel"', "City Hotel"),
        ('"City, Old Town"', "City, Old Town"),
        ('"The ""City"""', 'The "City"'),
    ],
)
def test_quotes_late_in_the_file_are_not_part_of_the_value(
    tmp_path: Path, late: str, name: str
) -> None:
    """The quote character was guessed from the start of the file (audit M18)."""
    header, first, *_ = FLAT_CSV.read_text(encoding="utf-8").splitlines()
    rest = first.removeprefix("City Hotel")
    source = tmp_path / "late.csv"
    source.write_text(
        "\n".join([header, *[first] * MANY, late + rest, ""]), encoding="utf-8", newline="\n"
    )
    want = {"City Hotel": MANY}
    want[name] = want.get(name, 0) + 1
    assert _hotels(source, _ingest()) == want


def test_the_delimiter_is_stated_by_the_profile(tmp_path: Path) -> None:
    source = tmp_path / "semicolons.csv"
    source.write_text(FLAT_CSV.read_text(encoding="utf-8").replace(",", ";"), encoding="utf-8")
    assert _hotels(source, _ingest(delimiter=";")) == _hotels(FLAT_CSV, _ingest())
    with pytest.raises(ContractError, match="lacks columns"):
        _hotels(source, _ingest())


def test_a_hash_sign_in_the_file_is_not_a_comment(tmp_path: Path) -> None:
    """The comment character was guessed: such a row was cut short or left out without a word."""
    header, first, *_ = FLAT_CSV.read_text(encoding="utf-8").splitlines()
    rest = first.removeprefix("City Hotel")
    source = tmp_path / "hash.csv"
    source.write_text("\n".join([header, first, "#1 Hotel" + rest, first + "#", ""]), "utf-8")
    assert _hotels(source, _ingest()) == {"City Hotel": 2, "#1 Hotel": 1}
