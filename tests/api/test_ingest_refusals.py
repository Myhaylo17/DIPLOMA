"""Files, names and ids that must not get in, and what must be left of them: nothing."""

# ruff: noqa: E501  (the table of broken files: one line per case)

from __future__ import annotations

import gzip
import io
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from _auth import as_user
from _ingest import (
    API,
    HEADER,
    MAPPING,
    csv_bytes,
    error_of,
    finished,
    ingest_settings,
    json_bytes,
    load,
    loaded,
    parquet_bytes,
    rows,
    start,
    upload,
    uploaded,
)
from kpitree.api.app import create_app
from kpitree.api.upload_body import OVERHEAD, shown_name
from kpitree.common import db
from kpitree.common.settings import Settings

MAX_BYTES = 200_000
INJECTION = 'x"; DROP TABLE gold_kpi_agg; --'


@pytest.fixture(scope="module")
def cfg(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    root = tmp_path_factory.mktemp("refusals")
    return ingest_settings(
        root, ingest_max_mb=MAX_BYTES / 2**20, ingest_max_rows=5000, ingest_max_uploads=1000
    )


@pytest.fixture(scope="module")
def client(cfg: Settings) -> Iterator[TestClient]:
    with as_user(create_app(cfg)) as c:
        yield c


def _parquet(table: pa.Table) -> bytes:
    out = io.BytesIO()
    pq.write_table(table, out)
    return out.getvalue()


def _with_header(*names: str) -> bytes:
    return csv_bytes([("2024-01-01", "a", 1)], names)


def _long_quote() -> bytes:
    return b'date,product,price\n2024-01-01,"never closed,1\n2024-01-02,b,2\n'


def _flipped(data: bytes) -> bytes:
    """One wrong byte inside the packed data: the checksum at the end notices."""
    at = len(data) - 6  # inside the checksum itself, so that the text still unpacks
    return data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1 :]


PACKED = gzip.compress(csv_bytes(rows()))
BROKEN: dict[str, tuple[str, bytes, int, str]] = {
    "empty csv": ("a.csv", b"", 422, "empty_file"),
    "blank csv": ("a.csv", b"\xef\xbb\xbf \r\n \r\n", 422, "empty_file"),
    "header only": ("a.csv", b"date,product,price\n", 422, "empty_file"),
    "binary as csv": ("a.csv", bytes(range(256)) * 20, 422, "unreadable_file"),
    "zip as csv": ("a.csv", b"PK\x03\x04\x14\x00\x00\x00rest", 422, "unreadable_file"),
    "cp1251": ("a.csv", "дата;сума\n1;2\n".encode("cp1251"), 422, "unreadable_file"),
    "utf-16": ("a.csv", "date,price\n1,2\n".encode("utf-16"), 422, "unreadable_file"),
    "one column": ("a.csv", b"date\n2024-01-01\n", 422, "unreadable_file"),
    "open quote": ("a.csv", _long_quote(), 422, "unreadable_file"),
    "ragged row": ("a.csv", b"a,b,c\n1,2,3\n1,2\n1,2,3\n", 422, "unreadable_file"),
    "text as parquet": ("a.parquet", b"date,price\n1,2\n", 422, "unreadable_file"),
    "cut parquet": ("a.parquet", parquet_bytes(rows())[:-200], 422, "unreadable_file"),
    "magic only": ("a.parquet", b"PAR1" + b"\0" * 64 + b"PAR1", 422, "unreadable_file"),
    "text as gzip": ("a.csv.gz", b"date,price\n1,2\n", 422, "unreadable_file"),
    "empty gzip file": ("a.csv.gz", b"", 422, "empty_file"),
    "nothing in gzip": ("a.csv.gz", gzip.compress(b""), 422, "empty_file"),
    "cut gzip": ("a.csv.gz", PACKED[:-20], 422, "unreadable_file"),
    "gzip with a wrong checksum": ("a.csv.gz", _flipped(PACKED), 422, "unreadable_file"),
    "text after gzip": ("a.csv.gz", PACKED + b"more", 422, "unreadable_file"),
    "packed twice": ("a.csv.gz", gzip.compress(PACKED), 422, "unreadable_file"),
    "too many rows in gzip": ("a.csv.gz", gzip.compress(b"a,b\n" + b"1,2\n" * 5001), 422, "too_many_rows"),
    "injection in a packed header": ("a.csv.gz", gzip.compress(_with_header("date", INJECTION, "price")), 422, "unsafe_column_name"),
    "gzip of another file": ("a.gz", PACKED, 415, "unsupported_file_type"),
    "packed json": ("a.json.gz", gzip.compress(b"[]"), 415, "unsupported_file_type"),
    "csv as json": ("a.json", b"date,price\n1,2\n", 422, "unreadable_file"),
    "cut json": ("a.json", json_bytes(rows(), lines=False)[:-40], 422, "unreadable_file"),
    "broken line": ("a.jsonl", b'{"a": 1}\n{"a": \n{"a": 2}\n', 422, "unreadable_file"),
    "text after the list": ("a.json", b'[{"a": 1, "b": 2}] x', 422, "unreadable_file"),
    "NaN": ("a.json", b'[{"a": NaN, "b": 2}]', 422, "unreadable_file"),
    "empty list": ("a.json", b"[]", 422, "empty_file"),
    "list of lists": ("a.json", b"[[1, 2], [3, 4]]", 422, "nested_data"),
    "record in a record": ("a.json", b'[{"a": {"b": 1}}]', 422, "nested_data"),
    "list in a line": ("a.ndjson", b'{"a": 1}\n{"a": [1, 2]}\n', 422, "nested_data"),
    "very deep": ("a.json", b"[" + b'{"a":' * 20000 + b"1" + b"}" * 20000 + b"]", 422, "nested_data"),
    "same name twice in a record": ("a.json", b'[{"a": 1, "a": 2}]', 422, "duplicate_column_names"),
    "spreadsheet": ("a.xlsx", b"PK\x03\x04", 415, "unsupported_file_type"),
    "no extension": ("data", b"a,b\n1,2\n", 415, "unsupported_file_type"),
    "double extension": ("a.csv.exe", b"a,b\n1,2\n", 415, "unsupported_file_type"),
    "injection in a header": ("a.csv", _with_header("date", INJECTION, "price"), 422, "unsafe_column_name"),
    "half an injection": ("a.csv", _with_header("date", "'; select", "price"), 422, "unsafe_column_name"),
    "comment in a header": ("a.csv", _with_header("date", "a -- b", "price"), 422, "unsafe_column_name"),
    "block comment": ("a.csv", _with_header("date", "a /* b", "price"), 422, "unsafe_column_name"),
    "empty header": ("a.csv", _with_header("date", "", "price"), 422, "unsafe_column_name"),
    "line break in a header": ("a.csv", _with_header("date", "a\nb", "price"), 422, "unsafe_column_name"),
    "long header": ("a.csv", _with_header("date", "x" * 121, "price"), 422, "unsafe_column_name"),
    "injection in a json key": ("a.json", json.dumps([{INJECTION: 1, "b": 2}]).encode(), 422, "unsafe_column_name"),
    "injection in a parquet column": ("a.parquet", _parquet(pa.table({INJECTION: [1], "b": [2]})), 422, "unsafe_column_name"),
    "duplicate headers": ("a.csv", _with_header("date", "price", "price"), 422, "duplicate_column_names"),
    "too many columns": ("a.csv", _with_header(*(f"c{i}" for i in range(101))).replace(b"2024-01-01,a,1", b",".join([b"1"] * 101)), 422, "too_many_columns"),
    "too many rows": ("a.csv", b"a,b\n" + b"1,2\n" * 5001, 422, "too_many_rows"),
    "nested parquet": ("a.parquet", _parquet(pa.table({"a": [[1, 2]], "b": [1]})), 422, "nested_data"),
    "struct in parquet": ("a.parquet", _parquet(pa.table({"a": [{"x": 1}], "b": [1]})), 422, "nested_data"),
    "bytes in parquet": ("a.parquet", _parquet(pa.table({"a": [b"\xff"], "b": [1]})), 422, "unreadable_file"),
    "many rows in few bytes": ("a.parquet", _parquet(pa.table({"a": pa.repeat(1, 3_000_000), "b": pa.repeat(1, 3_000_000)})), 422, "too_many_rows"),
}  # fmt: skip


@pytest.mark.parametrize("case", list(BROKEN))
def test_a_file_that_cannot_be_used_is_refused_and_removed(
    client: TestClient, cfg: Settings, case: str
) -> None:
    name, data, status, code = BROKEN[case]
    assert len(data) <= MAX_BYTES
    body = error_of(upload(client, name, data), status)
    assert body["code"] == code, body
    assert list(cfg.uploads_dir.iterdir()) == []


def test_a_parquet_file_that_unpacks_to_too_much_is_refused(tmp_path: Path) -> None:
    """A long text stored once and used by every row: few bytes on disk, gigabytes as text."""
    column = pa.DictionaryArray.from_arrays(pa.array([0] * 100_000, pa.int32()), ["x" * 100_000])
    data = _parquet(pa.table({"a": column, "b": pa.repeat(1, 100_000)}))
    assert len(data) < 1_000_000
    with as_user(create_app(ingest_settings(tmp_path))) as client:
        assert error_of(upload(client, "bomb.parquet", data), 413)["code"] == "file_too_large"


def test_a_gzip_bomb_is_stopped_at_the_limit(tmp_path: Path) -> None:
    """64 MB of one letter in 64 kB: refused while it is unpacked, before it fills the disk."""
    data = gzip.compress(b"a,b\n" + b"x" * (64 * 2**20))
    assert len(data) < 100_000
    cfg = ingest_settings(tmp_path, ingest_max_unpacked_mb=2)
    with as_user(create_app(cfg)) as client:
        assert error_of(upload(client, "bomb.csv.gz", data), 413)["code"] == "file_too_large"
        assert list(cfg.uploads_dir.iterdir()) == []


# ---- size ------------------------------------------------------------------------------------


def _multipart(data: bytes) -> tuple[bytes, dict[str, str]]:
    body = (
        b'--xx\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
        + data
        + b"\r\n--xx--\r\n"
    )
    return body, {"content-type": "multipart/form-data; boundary=xx"}


def test_a_large_file_is_refused_by_its_stated_length(client: TestClient, cfg: Settings) -> None:
    body, headers = _multipart(b"a,b\n" + b"1,2\n" * 100_000)
    response = client.post(f"{API}/ingest/upload", content=body, headers=headers)
    assert error_of(response, 413)["code"] == "file_too_large"
    assert list(cfg.uploads_dir.iterdir()) == []


@pytest.mark.parametrize("lie", [False, True])
def test_a_large_file_without_an_honest_length_is_stopped_while_it_streams(
    client: TestClient, cfg: Settings, lie: bool
) -> None:
    body, headers = _multipart(b"a,b\n" + b"1,2\n" * 1_000_000)
    read = 0

    def chunks() -> Iterator[bytes]:
        nonlocal read
        for i in range(0, len(body), 16_384):
            read += 16_384
            yield body[i : i + 16_384]

    if lie:
        headers["content-length"] = "100"
    response = client.post(f"{API}/ingest/upload", content=chunks(), headers=headers)
    assert error_of(response, 413)["code"] == "file_too_large"
    assert list(cfg.uploads_dir.iterdir()) == []


def test_a_file_of_exactly_the_limit_is_read(client: TestClient) -> None:
    line = b"2024-01-01,abcdefghijklmnopqrstuvwxyz0123456789abcdefghijklmnop,1\n"
    data = b"date,product,price\n" + line * ((MAX_BYTES - 19) // len(line))
    data += b"\n" * (MAX_BYTES - len(data))
    assert len(data) == MAX_BYTES
    assert upload(client, "a.csv", data).status_code == 200
    assert error_of(upload(client, "a.csv", data + b"\n"), 413)["code"] == "file_too_large"
    assert OVERHEAD < MAX_BYTES


@pytest.mark.parametrize(
    "request_args",
    [
        {"content": b"a,b\n1,2\n", "headers": {"content-type": "text/csv"}},
        {"content": b"{}", "headers": {"content-type": "multipart/form-data"}},
        {"content": b"junk", "headers": {"content-type": "multipart/form-data; boundary=x"}},
        {"files": {"other": ("a.csv", b"a,b\n1,2\n")}},
        {"files": [("file", ("a.csv", b"a,b\n1,2\n")), ("file", ("b.csv", b"a,b\n1,2\n"))]},
        {"files": {"file": ("a.csv", b"a,b\n1,2\n")}, "data": {"more": "1"}},
        {},
    ],
    ids=["raw", "no boundary", "junk", "other part", "two files", "a field", "nothing"],
)
def test_a_body_that_is_not_one_file_is_refused(
    client: TestClient, cfg: Settings, request_args: dict[str, Any]
) -> None:
    response = client.post(f"{API}/ingest/upload", **request_args)
    assert error_of(response, 422)["code"] == "invalid_upload"
    assert not list(cfg.uploads_dir.glob("*/received"))


# ---- odd but legitimate headers --------------------------------------------------------------


@pytest.mark.parametrize(
    "names",
    [
        ("select", "from", "order"),
        ("' select", "it's [a] 100% #1 / b", "price (грн)"),
        ("Дата", "Товар", "Ціна"),
        ("gold_kpi_agg", "dq_quarantine", "silver_bookings"),
        ("src", "typed", "units_sold"),
        ("month", "period", "revenue"),
        ("__proto__", "constructor", "event_date"),
        ("ß", "SS", "ss"),
        ("😀", "🚗", "💰"),
    ],
)
def test_odd_headers_have_no_effect_but_their_label(
    client: TestClient, cfg: Settings, names: tuple[str, str, str]
) -> None:
    table = [(r[0], r[1], r[4]) for r in rows(2)]
    up = uploaded(client, "odd.csv", csv_bytes(table, names))
    assert [c["name"] for c in up["columns"]] == list(names)
    mapping = {"date": names[0], "segment_1": names[1], "unit_price": names[2]}
    job = finished(client, start(client, up, f"Odd {names[1]}", mapping).json()["job_id"])
    assert job["status"] == "succeeded", job["error"]
    where = {"profile": job["workspace_id"]}
    meta = client.get(f"{API}/meta/schema", params=where).json()
    assert meta["dimensions"][0]["label"] == names[1]
    for path in ("overview", "decomposition", "quality/summary", "quality/quarantine", "lineage"):
        assert client.get(f"{API}/{path}", params=where).status_code == 200
    con = db.connect(cfg.analytic_path(job["workspace_id"]), read_only=True, settings=cfg)
    try:
        total = db.scalar(con, "SELECT sum(revenue) FROM gold_kpi_agg")
    finally:
        con.close()
    assert total == sum(r[2] for r in table)
    client.delete(f"{API}/workspaces/{job['workspace_id']}")


def test_values_that_look_like_sql_or_markup_are_only_values(client: TestClient) -> None:
    evil = ["'; DROP TABLE gold_kpi_agg; --", '"', "<script>alert(1)</script>", "{x}", "$1", "=1+1"]
    table = [(d, v, 1, Decimal("2.00")) for d in ("2024-01-01", "2024-01-31", "2024-02-01",
             "2024-02-29") for v in evil]  # fmt: skip
    ws = loaded(client, "evil.csv", csv_bytes(table, ("date", "product", "quantity", "price")))
    meta = client.get(f"{API}/meta/schema", params={"profile": ws}).json()
    assert meta["dimensions"][0]["values"] == sorted(evil)
    chosen = json.dumps({"product": [evil[0]]})
    out = client.get(f"{API}/overview", params={"profile": ws, "filters": chosen})
    revenue = next(k for k in out.json()["kpis"] if k["id"] == "revenue")
    assert revenue["comparison"]["value"] == 4.0


# ---- paths -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("../../../evil.csv", "evil.csv"),
        ("..\\..\\windows\\evil.csv", "evil.csv"),
        ("C:\\temp\\evil.csv", "evil.csv"),
        ("a\u202evsc.csv", "avsc.csv"),
        ("Продажі 2024.csv", "Продажі 2024.csv"),
    ],
)
def test_the_name_of_the_file_is_never_a_path(
    client: TestClient, cfg: Settings, sent: str, shown: str
) -> None:
    cfg.uploads_dir.mkdir(parents=True, exist_ok=True)  # else the first upload of all makes it
    before = {p for p in cfg.data_dir.rglob("*") if cfg.uploads_dir not in p.parents}
    up = uploaded(client, sent, csv_bytes(rows()))
    assert up["file_name"] == shown
    directory = cfg.uploads_dir / up["upload_id"]
    assert sorted(p.name for p in directory.iterdir()) == [
        "owner",
        "source.csv",
        "upload.json",
    ]
    assert {p for p in cfg.data_dir.rglob("*") if cfg.uploads_dir not in p.parents} == before


def test_a_long_or_hidden_name_is_shortened() -> None:
    assert shown_name("x" * 500 + ".csv").endswith("….csv")
    assert len(shown_name("x" * 500 + ".csv")) <= 120
    assert shown_name("a\x00\r\n\x1b[31mb.csv") == "a[31mb.csv"
    assert shown_name("../") == ""


BAD_IDS = [
    "..",
    "../..",
    "..%2F..%2Fgold",
    "ws_../../../gold",
    "ws_ABCDEF012345",
    "ws_0123456789ab\n",
    "ws_0123456789abc",
    "ws_000000000000",
    "car_rental/../x",
    "_uploads",
    "*",
    "' OR 1=1 --",
]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_ids_that_the_server_did_not_make_find_nothing(client: TestClient, bad: str) -> None:
    assert error_of(client.get(f"{API}/overview", params={"profile": bad}), 404)["code"] == (
        "unknown_profile"
    )
    for call in (
        client.request("DELETE", f"{API}/workspaces/{bad}".replace("\n", "%0A")),
        client.get(f"{API}/ingest/jobs/{bad}".replace("\n", "%0A")),
    ):
        assert call.status_code in (404, 405), call.text
    body = {"upload_id": bad, "workspace_name": "x", "column_mapping": MAPPING}
    assert client.post(f"{API}/ingest/run", json=body).status_code == 422
    body["upload_id"] = "up_" + "0" * 32
    assert error_of(client.post(f"{API}/ingest/run", json=body), 404)["code"] == "unknown_upload"


# ---- choices ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def table_upload(client: TestClient) -> dict[str, Any]:
    wide = [(*r, f"id{i}", "03/04/2024") for i, r in enumerate(rows(5))]
    data = csv_bytes([(*r, "x") for r in wide * 2], (*HEADER, "row id", "slashed", "constant"))
    return uploaded(client, "choices.csv", data)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"date": None}, "invalid_mapping"),
        ({"segment_1": None}, "invalid_mapping"),
        ({"unit_price": None}, "invalid_mapping"),
        ({"amount": "price"}, "invalid_mapping"),  # both of a pair
        ({"date": "no such column"}, "invalid_mapping"),
        ({"no_such_target": "price"}, "invalid_mapping"),
        ({"segment_2": "product"}, "invalid_mapping"),  # one column twice
        ({"date": "product"}, "invalid_mapping"),  # wrong type
        ({"quantity": "price"}, "invalid_mapping"),
        ({"date": "slashed"}, "ambiguous_date_format"),
    ],
)
def test_a_mapping_that_does_not_fit_is_refused(
    client: TestClient, table_upload: dict[str, Any], change: dict[str, str | None], code: str
) -> None:
    mapping = {k: v for k, v in (MAPPING | change).items() if v is not None}
    response = start(client, table_upload, "Never made", mapping)  # type: ignore[arg-type]
    body = error_of(response, 422)
    assert body["code"] == code
    assert body["details"]
    names = [w["name"] for w in client.get(f"{API}/workspaces").json()["workspaces"]]
    assert "Never made" not in names


def test_a_format_that_does_not_fit_and_an_unknown_currency_are_refused(
    client: TestClient, table_upload: dict[str, Any]
) -> None:
    for more, code in (
        ({"date_format": "dmy_dot"}, "invalid_mapping"),
        ({"date_format": "'; --"}, "invalid_mapping"),
        ({"currency": "XXX"}, "unknown_currency"),
        ({"currency": "usd"}, "validation_error"),
    ):
        response = start(client, table_upload, "Never made", MAPPING, **more)
        assert error_of(response, 422)["code"] == code


def test_the_chosen_date_format_decides(client: TestClient) -> None:
    """Days up to 12 fit both orders: the file does not say which one is meant."""
    days = [date(2024, m, d) for m in (1, 2, 3) for d in range(1, 13)]
    table = [(d.strftime("%d/%m/%Y"), "a", Decimal("1.00")) for d in days]
    up = uploaded(client, "dates.csv", csv_bytes(table, ("date", "product", "price")))
    assert up["columns"][0]["date_formats"] == ["dmy_slash", "mdy_slash"]
    assert error_of(start(client, up), 422)["code"] == "ambiguous_date_format"
    job = finished(client, start(client, up, date_format="mdy_slash").json()["job_id"])
    # Read the other way round the days 1 to 3 of twelve months remain: no month is complete
    # except the ones between the first and the last.
    assert job["status"] == "succeeded", job["error"]
    first = client.get(f"{API}/meta/schema", params={"profile": job["workspace_id"]}).json()
    assert first["data_span"]["last_day"] == "2024-12-03"


def test_thousands_that_look_like_decimals_are_asked_for(client: TestClient) -> None:
    """``1.250`` is one and a quarter or 1,250: only the user knows."""
    days = [date(2024, m, d) for m in (1, 2) for d in range(1, 30)]
    days += [date(2024, 1, 30), date(2024, 1, 31)]
    table = [(d.strftime("%d.%m.%Y"), "a", "1.250") for d in days]
    data = csv_bytes(table, ("date", "product", "amount"), delimiter=";")
    up = uploaded(client, "thousands.csv", data)
    assert [c["id"] for c in up["decimal_separators"]] == [".", ","]
    refused = error_of(start(client, up), 422)
    assert refused["code"] == "ambiguous_decimal_separator"
    assert refused["details"] == {"decimal_separators": [".", ","]}
    for separator, name, february in ((",", "Thousands", 36250), (".", "Decimals", 36.25)):
        response = start(client, up, name, decimal_separator=separator)
        job = finished(client, response.json()["job_id"])
        assert job["status"] == "succeeded", job["error"]
        where = {"profile": job["workspace_id"]}
        kpis = client.get(f"{API}/overview", params=where).json()["kpis"]
        assert kpis[0]["comparison"]["value"] == pytest.approx(february)
        client.delete(f"{API}/workspaces/{job['workspace_id']}")
        up = uploaded(client, "thousands.csv", data)  # a used upload is removed


def test_a_separator_that_the_numbers_rule_out_is_refused(
    client: TestClient, table_upload: dict[str, Any]
) -> None:
    response = start(client, table_upload, "Never made", MAPPING, decimal_separator=",")
    assert error_of(response, 422)["code"] == "invalid_mapping"


def test_a_segment_with_too_many_values_is_refused(client: TestClient) -> None:
    table = [(date(2024, 1, 1) + timedelta(days=i), f"P{i}", Decimal(1)) for i in range(60)]
    up = uploaded(client, "many.csv", csv_bytes(table, ("date", "product", "price")))
    assert up["columns"][1]["distinct"] == 51
    assert "segment_1" not in up["suggested_mapping"]
    mapping = {"date": "date", "segment_1": "product", "unit_price": "price"}
    body = error_of(start(client, up, "Many", mapping), 422)
    assert body["code"] == "too_many_segment_values"
    assert body["details"] == {"columns": ["product"]}


@pytest.mark.parametrize("name", [" ", "\u200b", "a\nb", "a\x00b", "a\u202eb", "\u2028"], ids=ascii)
def test_a_name_that_cannot_be_shown_is_refused(
    client: TestClient, table_upload: dict[str, Any], name: str
) -> None:
    code = error_of(start(client, table_upload, name, MAPPING), 422)["code"]
    assert code == "invalid_workspace_name"


# ---- content ---------------------------------------------------------------------------------


def test_too_few_months_say_what_the_file_covers(client: TestClient) -> None:
    table = [r for r in rows(3) if r[0] != date(2024, 3, 31)][4:]  # from 31 January to 1 March
    job = load(client, "short.csv", csv_bytes(table))
    assert job["status"] == "failed" and job["error"]["code"] == "not_enough_months"
    assert "2024-01-31 to 2024-03-01" in job["error"]["message"]
    assert "hold 1 complete month;" in job["error"]["message"]
    assert job["stage"] == "gold" and job["rows_passed"] == len(table)


def test_absurd_and_fractional_quantities_do_not_reach_the_totals(client: TestClient) -> None:
    good = rows(3) * 10
    odd = [
        (date(2024, 2, 5), "Tea", "North", q, Decimal("0.01"), "completed")
        for q in ("1000000001", "2.5", "99999999999999999999999999", "-3", "1e3")
    ]
    job = load(client, "odd quantity.csv", csv_bytes([*good, *odd]))
    assert job["status"] == "succeeded", job["error"]
    assert job["rows_quarantined"] == len(odd)
    counts = {r["code"]: r["rows"] for r in job["quarantined_by_rule"]}
    assert counts == {"U01": 3, "U05": 1, "U06": 1}
    where = {"profile": job["workspace_id"]}
    items = client.get(f"{API}/quality/quarantine", params=where).json()["items"]
    assert {i["raw_payload"]["quantity"] for i in items} == {r[3] for r in odd}  # as written


def test_a_billion_units_in_a_row_are_exact(client: TestClient, cfg: Settings) -> None:
    days = (date(2024, 1, 1), date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 29))
    table = [(d, "a", 10**9, Decimal("9.99")) for d in days]
    header = ("date", "product", "quantity", "price")
    job = load(client, "billion.csv", csv_bytes(table, header))
    # Two rows are worth 19,980,000,000 in a month: more than the money type of a total holds.
    assert job["error"]["code"] == "amount_too_large"
    assert job["stage"] == "gold"
    small = [(d, s, n, Decimal("0.01")) for d, s, n, _ in table]
    ws = loaded(client, "billion cents.csv", csv_bytes(small, header))
    con = db.connect(cfg.analytic_path(ws), read_only=True, settings=cfg)
    try:
        assert db.fetch_one(con, "SELECT sum(units_sold), sum(revenue) FROM gold_kpi_agg") == (
            4 * 10**9,
            Decimal("40000000.00"),
        )
    finally:
        con.close()


def test_nothing_of_a_failed_job_is_left(client: TestClient, cfg: Settings) -> None:
    with closing(sqlite3.connect(cfg.app_state_db)) as con:
        states = dict(con.execute("SELECT workspace_id, status FROM workspaces").fetchall())
        failed = [
            r[0]
            for r in con.execute("SELECT workspace_id FROM ingest_jobs WHERE status = 'failed'")
        ]
        runs = [r[0] for r in con.execute("SELECT run_id FROM batches").fetchall()]
    assert set(states.values()) <= {"ready"}
    on_disk = {p.name for p in cfg.workspaces_dir.iterdir()} - {"_uploads"}
    assert on_disk == set(states)
    assert not {f for f in failed for r in runs if r.startswith(f)}


def test_a_changed_byte_in_a_parquet_file_with_checksums_is_noticed(client: TestClient) -> None:
    sink = io.BytesIO()
    table = pa.table({"a": [f"{i:08d}" for i in range(1000)], "b": range(1000)})
    pq.write_table(table, sink, write_page_checksum=True, compression="none", use_dictionary=False)
    data = sink.getvalue()
    at = data.index(b"00000500")
    changed = data[:at] + b"1" + data[at + 1 :]
    assert error_of(upload(client, "a.parquet", changed), 422)["code"] == "unreadable_file"
