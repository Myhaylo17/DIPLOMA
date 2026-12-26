"""Source headers of the flat loader: mapping, normalization and names the loader uses itself."""

from __future__ import annotations

import csv
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from _support import FLAT_CSV, FLAT_PROFILE, PROFILES, make_settings
from kpitree.common import db
from kpitree.common.errors import ConfigError, ContractError
from kpitree.common.settings import Settings
from kpitree.common.sql import load_statements
from kpitree.contracts.ingest import INTERNAL_NAMES, FlatIngest, flat_tables
from kpitree.etl.flat import FlatResult, load_ingest, run_flat
from kpitree.etl.headers import column_names, normalize, read_headers

# `run_flat` on the fixture with the code of 5aebd00, before headers were normalized (M20).
GOLDEN_HASH = "2359bbfc94edf8e2fd172a9c721c8664973ce1956f8f1ea348cb85f385b05ac0"
# The gold tables, then the findings of the rules.
GOLD = (
    "SELECT * FROM gold_kpi_daily ORDER BY ALL",
    "SELECT * FROM gold_kpi_agg ORDER BY ALL",
    "SELECT extract_seq, rule_code, reason FROM quarantine_records ORDER BY ALL",
    "SELECT extract_seq, rule_code, reason FROM dq_warnings ORDER BY ALL",
)
Section = dict[str, Any]


def _section() -> Section:
    data = yaml.safe_load((PROFILES / f"{FLAT_PROFILE}.yaml").read_text(encoding="utf-8"))
    section: Section = data["ingest"]
    return section


def _ingest(**update: object) -> FlatIngest:
    return FlatIngest.model_validate(_section() | update)


def _load(root: Path, source: Path, section: Section | None = None) -> tuple[Settings, FlatResult]:
    """The full pipeline with ``section`` as the profile's way of reading ``source``."""
    profiles = root / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    (profiles / f"{FLAT_PROFILE}.yaml").write_text(
        yaml.safe_dump({"ingest": section or _section()}, allow_unicode=True), encoding="utf-8"
    )
    settings = make_settings(root).model_copy(update={"profiles_dir": profiles})
    return settings, run_flat(FLAT_PROFILE, source, settings=settings)


def _rows(flat: tuple[Settings, FlatResult], sql: str) -> list[tuple[Any, ...]]:
    settings, result = flat
    con = db.connect(result.database, read_only=True, settings=settings)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _fixture() -> tuple[list[str], list[list[str]]]:
    with FLAT_CSV.open(encoding="utf-8", newline="") as f:
        header, *rows = csv.reader(f)
    return header, rows


def _write(path: Path, header: list[str], rows: list[list[str]], encoding: str = "utf-8") -> Path:
    with path.open("w", encoding=encoding, newline="") as f:
        csv.writer(f).writerows([header, *rows])
    return path


@pytest.fixture(scope="module")
def clean(tmp_path_factory: pytest.TempPathFactory) -> tuple[Settings, FlatResult]:
    return _load(tmp_path_factory.mktemp("clean"), FLAT_CSV)


# ---- the shipped profile ---------------------------------------------------------------------


def test_the_shipped_profile_gives_the_same_content_as_before(tmp_path: Path) -> None:
    settings = make_settings(tmp_path).model_copy(update={"profiles_dir": PROFILES})
    assert run_flat(FLAT_PROFILE, FLAT_CSV, settings=settings).content_hash == GOLDEN_HASH


# ---- normalization ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("lead_time", "lead_time"),
        ("LEAD TIME", "lead_time"),
        ("  Lead--Time (days) ", "lead_time_days"),
        ("﻿Hotel", "hotel"),
        ("_payload", "payload"),
        ("2nd night", "col_2nd_night"),
        ("Hotel; DROP TABLE typed; --", "hotel_drop_table_typed"),
        ('a "quoted" name', "a_quoted_name"),
        ("Ціна", ""),
        ("Ціна (EUR)", "eur"),
        ("", ""),
        ("Units", "units_src"),
        ("DATE", "date_src"),
        ("revenue", "revenue_src"),
        ("units_src", "units_src"),
    ],
)
def test_a_header_is_normalized(header: str, name: str) -> None:
    assert normalize(header) == name


def test_headers_are_read_without_bom_quotes_and_outer_spaces(tmp_path: Path) -> None:
    source = tmp_path / "h.csv"
    source.write_bytes('﻿"Price, EUR" ; "The ""Rate""";last\r\n1;2;3\r\n'.encode())
    assert read_headers(source, ";") == ["Price, EUR", 'The "Rate"', "last"]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "no headers"),
        (b"\nhotel,adr\n", "no headers"),
        (b",,\n1,2,3\n", "no headers"),
        ("готель,ціна\n".encode("cp1251"), "UTF-8"),
        ("hotel,adr\n".encode("utf-16"), "UTF-8"),
    ],
)
def test_a_file_without_a_readable_header_is_refused(
    tmp_path: Path, content: bytes, message: str
) -> None:
    source = tmp_path / "h.csv"
    source.write_bytes(content)
    with pytest.raises(ContractError, match=message):
        read_headers(source, ",")


def _text(rows: list[list[str]]) -> list[str]:
    return [",".join(r) for r in rows]


@pytest.mark.parametrize("row", [0, 12, -1])
def test_an_unclosed_quote_never_drops_the_rest_of_the_file(tmp_path: Path, row: int) -> None:
    """DuckDB ends the file silently at a quote that nothing closes."""
    header, *lines = _text(list(csv.reader(FLAT_CSV.read_text(encoding="utf-8").splitlines())))
    lines[row] = '"' + lines[row]
    source = tmp_path / "broken.csv"
    source.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    with pytest.raises(ContractError, match="rows"):
        _load(tmp_path, source)


def test_quoted_line_breaks_and_blank_lines_are_not_broken_rows(tmp_path: Path) -> None:
    header, rows = _fixture()
    header, rows = [*header, "note"], [[*r, "two\nlines, and a comma"] for r in rows]
    source = _write(tmp_path / "notes.csv", header, rows)
    source.write_text(source.read_text(encoding="utf-8") + "\n\n", encoding="utf-8")
    _, result = _load(tmp_path, source)
    assert result.rows_in == len(rows)


def test_bytes_that_are_not_utf8_after_the_header_give_a_clear_error(tmp_path: Path) -> None:
    source = tmp_path / "bytes.csv"
    source.write_bytes(FLAT_CSV.read_bytes() + "готель,1\n".encode("cp1251"))
    with pytest.raises(ContractError, match="UTF-8"):
        _load(tmp_path, source)


# ---- headers against the profile -------------------------------------------------------------


def test_columns_the_profile_does_not_read_never_stop_a_load() -> None:
    header, _ = _fixture()
    extra = ["Примітка", "", "Note", "note", "column 3", "_column_3"]
    names = column_names([*header, *extra], _ingest())
    n = len(header)
    # Without a name, or with a name two of them share, a column is called by its position.
    assert names == [*header, *(f"_column_{n + i}" for i in range(1, 7))]
    assert len(set(names)) == len(names)


def test_two_headers_for_a_needed_column_are_an_error() -> None:
    header, _ = _fixture()
    with pytest.raises(ConfigError, match="several headers") as exc:
        column_names([*header, " ADR "], _ingest())
    assert exc.value.context["columns"] == {"adr": ["adr", " ADR "]}
    assert "column_mapping" in str(exc.value)
    # The mapping decides between them.
    names = column_names([*header, "ADR"], _ingest(column_mapping={"adr": "ADR"}))
    assert names[header.index("adr")] == f"_column_{header.index('adr') + 1}"
    assert names[-1] == "adr"


def test_a_mapped_header_that_occurs_twice_is_an_error() -> None:
    header, _ = _fixture()
    twice = ["Price" if h == "adr" else h for h in header] + ["Price"]
    with pytest.raises(ConfigError, match="several headers"):
        column_names(twice, _ingest(column_mapping={"adr": "Price"}))


def test_a_missing_column_names_the_real_headers() -> None:
    header, _ = _fixture()
    real = ["Ціна" if h == "adr" else h for h in header]
    with pytest.raises(ContractError, match="lacks columns") as exc:
        column_names(real, _ingest())
    assert exc.value.context["missing"] == ["adr"]
    assert exc.value.context["headers"] == real
    assert "ingest.column_mapping" in str(exc.value)


def test_a_mapped_header_is_never_replaced_by_a_similar_one() -> None:
    header, _ = _fixture()  # it has `adr`, which the profile says is not the price
    with pytest.raises(ContractError, match=r"adr \(mapped to 'Net price'\)"):
        column_names(header, _ingest(column_mapping={"adr": "Net price"}))


# ---- the profile -----------------------------------------------------------------------------


def _rule(fields: list[str]) -> Section:
    rule: Section = dict(_section()["rules"][5]) | {
        "code": "H20",
        "name": "extra",
        "when": {"fields": fields, "op": "is_null"},
    }
    return rule


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s.update(column_mapping={"adrr": "ADR"}), "nothing in the ingest section"),
        (
            lambda s: s.update(column_mapping={"adr": "X", "adults": " X "}),
            "two names for the same header",
        ),
        (lambda s: s.update(column_mapping={"units": "Units"}), "units_src"),
        (lambda s: s.update(column_mapping={"adr": "  "}), "at least 1 character"),
        (lambda s: s.update(column_mapping={"A DR": "x"}), "should match pattern"),
        # `units` is what the loader adds up, so it cannot also be a column of the file.
        (lambda s: s.update(units=["units"]), "units_src"),
        (lambda s: s["arrival"].update(year="date"), "date_src"),
        (lambda s: s["cancelled"].update(column="cancelled"), "cancelled_src"),
        (lambda s: s["dimensions"].update(room_type="period"), "period_src"),
        (lambda s: s["rules"].append(_rule(["revenue"])), "revenue_src"),
        (lambda s: s.update(dimensions={"revenue": "hotel"}), "rename them"),
    ],
)
def test_an_ambiguous_profile_is_refused_at_load(
    tmp_path: Path, change: Callable[[Section], None], message: str
) -> None:
    section = _section()
    change(section)
    (tmp_path / "bad.yaml").write_text(yaml.safe_dump({"ingest": section}), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_ingest(Settings(profiles_dir=tmp_path), "bad")


def test_the_internal_names_cover_every_table() -> None:
    ingest = _ingest()
    t = flat_tables(ingest)
    own = set(ingest.source_columns) | set(ingest.dimensions)
    for spec in (t.raw, t.bronze, t.silver, t.daily, t.monthly, t.alerts):
        added = {n for n in spec.schema.names if not n.startswith("_")} - own
        assert added <= INTERNAL_NAMES, spec.name


# ---- the whole pipeline ----------------------------------------------------------------------

DIRTY = {
    "hotel": "HOTEL, name",
    "is_canceled": " Is Canceled ",
    "lead_time": "Lead-Time",
    "arrival_date_year": "Arrival date (YEAR)",
    "arrival_date_month": "Arrival Date / Month",
    "arrival_date_day_of_month": "arrival.date.day.of.month",
    "stays_in_weekend_nights": "units",
    "stays_in_week_nights": "Date",
    "adr": 'Ціна, "EUR"',
    "reserved_room_type": "REVENUE",
}


def _dirty_section() -> Section:
    """The shipped profile for a file whose nights, room type and price have awkward headers."""
    text = json.dumps(_section(), default=str)
    for name, own in {
        "stays_in_weekend_nights": "units_src",
        "stays_in_week_nights": "date_src",
        "reserved_room_type": "revenue_src",
    }.items():
        text = text.replace(f'"{name}"', f'"{own}"')
    section: Section = json.loads(text)
    section["column_mapping"] = {"hotel": "HOTEL, name", "adr": 'Ціна, "EUR"'}
    return section


def test_a_dirty_copy_of_the_file_gives_the_same_gold(
    tmp_path: Path, clean: tuple[Settings, FlatResult]
) -> None:
    header, rows = _fixture()
    source = _write(
        tmp_path / "dirty.csv",
        [*(DIRTY.get(h, h.upper()) for h in header), "Примітка", "s", "is_copy", "Note", "note"],
        [[*r, "x", "1", "2", "3", "4"] for r in rows],
        encoding="utf-8-sig",
    )
    flat = _load(tmp_path, source, _dirty_section())
    # A reason names the columns as this profile does, so only the rules are compared.
    for sql in (*GOLD[:2], *(q.replace(", reason", "") for q in GOLD[2:])):
        got = _rows(flat, sql)
        assert got == _rows(clean, sql) and got
    # The payload has the names of the profile, which its quality section refers to.
    payload = json.loads(_rows(flat, "SELECT raw_payload FROM quarantine_records LIMIT 1")[0][0])
    assert {"adr", "units_src", "date_src", "revenue_src", "hotel"} <= set(payload)


def test_a_rule_on_units_tests_the_sum_and_one_on_units_src_the_column(tmp_path: Path) -> None:
    header, rows = _fixture()
    weekend = header.index("stays_in_weekend_nights")
    names = ["units" if h == "stays_in_weekend_nights" else h for h in header]
    section = _section() | {"units": ["units_src", "stays_in_week_nights"]}
    zero = {"op": "eq", "value": 0}
    section["rules"] = [
        *section["rules"],
        _rule(["adults"]) | {"code": "H21", "when": {"fields": ["units"], **zero}},
        _rule(["adults"]) | {"code": "H22", "when": {"fields": ["units_src"], **zero}},
    ]
    flat = _load(tmp_path, _write(tmp_path / "units.csv", names, rows), section)
    flagged = _rows(flat, "SELECT rule_code, extract_seq FROM dq_warnings")
    rejected = {s for (s,) in _rows(flat, "SELECT extract_seq FROM quarantine_records")}
    want = {i for i, r in enumerate(rows, start=1) if r[weekend] == "0"} - rejected
    assert {s for code, s in flagged if code == "H22"} == want and want
    # H05 already rejected every stay whose nights add up to zero.
    assert not [s for code, s in flagged if code == "H21"]


def test_an_unread_column_named_like_a_tested_field_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, clean: tuple[Settings, FlatResult]
) -> None:
    header, rows = _fixture()
    source = _write(tmp_path / "more.csv", [*header, "Units"], [[*r, "999"] for r in rows])
    with caplog.at_level(logging.WARNING, logger="kpitree.etl.flat"):
        flat = _load(tmp_path, source)
    assert [r.getMessage() for r in caplog.records if r.name == "kpitree.etl.flat"] == [
        "rules on units test the derived field; the source column is units_src"
    ]
    assert all(_rows(flat, sql) == _rows(clean, sql) for sql in GOLD)


def _sql_words() -> list[str]:
    """Every word of the loader's SQL: keywords, functions, tables, aliases and columns."""
    text = " ".join(load_statements("kpitree.etl", "flat.sql").values()).lower()
    return sorted(set(re.findall(r"\b[a-z][a-z0-9_]*", text)) | INTERNAL_NAMES)


def test_no_word_of_the_sql_collides_with_a_source_column(
    tmp_path: Path, clean: tuple[Settings, FlatResult]
) -> None:
    """Each word is a header, is read by a rule, and its value must not leak into any table."""
    words = [w for w in _sql_words() if not w.endswith("_src")]
    names = [normalize(w) for w in words]
    header, rows = _fixture()
    source = _write(
        tmp_path / "words.csv", [*header, *words], [[*r, *(f"!{w}" for w in words)] for r in rows]
    )
    section = _section()
    section["rules"] = [*section["rules"], _rule(names)]
    flat = _load(tmp_path, source, section)
    assert all(_rows(flat, sql) == _rows(clean, sql) for sql in GOLD)
    payload = json.loads(_rows(flat, "SELECT raw_payload FROM quarantine_records LIMIT 1")[0][0])
    assert {n: payload[n] for n in names} == {n: f"!{w}" for n, w in zip(names, words, strict=True)}


def test_no_word_of_the_sql_collides_with_a_segment(
    tmp_path: Path, clean: tuple[Settings, FlatResult]
) -> None:
    words = [w for w in _sql_words() if w not in INTERNAL_NAMES]
    header, rows = _fixture()
    source = _write(tmp_path / "words.csv", [*header, *words], [[*r, *words] for r in rows])
    section = _section()
    # Every segment has the value of another word's column, so a mix-up would show.
    section["dimensions"] |= dict(zip(words, [*words[1:], words[0]], strict=True))
    flat = _load(tmp_path, source, section)
    core = "period, hotel, room_type, units_sold, bookings_count, cancelled_count, revenue"
    sql = f"SELECT {core} FROM gold_kpi_agg ORDER BY ALL"
    assert _rows(flat, sql) == _rows(clean, sql)
    segments = ", ".join(f'"{w}"' for w in words)
    assert _rows(flat, f"SELECT DISTINCT {segments} FROM gold_kpi_agg") == [(*words[1:], words[0])]
