"""Helpers of the ingest tests: an application on a private data directory, files and jobs."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import time
from calendar import monthrange
from collections.abc import Iterator, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pyarrow as pa
import pyarrow.parquet as pq
from fastapi.testclient import TestClient
from httpx import Response

from _support import PROFILES, REGISTRY, make_settings
from kpitree.common.settings import Settings

API = "/api/v1"
HEADER = ("date", "product", "region", "quantity", "price", "status")
MAPPING = {
    "date": "date",
    "segment_1": "product",
    "segment_2": "region",
    "quantity": "quantity",
    "unit_price": "price",
    "status": "status",
}
Row = tuple[date, str, str, int, Decimal, str]


def ingest_settings(root: Path, **changes: object) -> Settings:
    """Settings below ``root`` with the shipped profiles."""
    return make_settings(root).model_copy(
        update={"profiles_dir": PROFILES, "registry_path": REGISTRY, **changes}
    )


def rows(months: int = 3, first: date = date(2024, 1, 1)) -> list[Row]:
    """Small complete months: every product and region on the first and the last day."""
    out: list[Row] = []
    for m in range(months):
        year, month = first.year + (first.month - 1 + m) // 12, (first.month - 1 + m) % 12 + 1
        for day in (1, monthrange(year, month)[1]):
            for i, product in enumerate(("Tea", "Coffee")):
                for j, region in enumerate(("North", "Київ")):
                    price = Decimal(1050 + 317 * i + 41 * j + 13 * m + day) / 100
                    status = "cancelled" if (m, day, i, j) == (1, 1, 0, 0) else "completed"
                    out.append(
                        (date(year, month, day), product, region, 1 + i + j + m, price, status)
                    )
    return out


def csv_bytes(
    table: Sequence[Sequence[object]],
    header: Sequence[str] = HEADER,
    *,
    delimiter: str = ",",
    decimal: str = ".",
    bom: bool = False,
) -> bytes:
    """A CSV file; decimals are written with ``decimal``."""
    text = io.StringIO()
    writer = csv.writer(text, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow(header)
    for row in table:
        writer.writerow(
            [str(v).replace(".", decimal) if isinstance(v, Decimal) else v for v in row]
        )
    return text.getvalue().encode("utf-8-sig" if bom else "utf-8")


def records(table: Sequence[Row]) -> list[dict[str, object]]:
    """Rows as JSON records; the price stays a number with all its digits."""
    return [
        {
            "date": d.isoformat(),
            "product": p,
            "region": r,
            "quantity": q,
            "price": float(x),
            "status": s,
        }
        for d, p, r, q, x, s in table
    ]


def json_bytes(table: Sequence[Row], *, lines: bool) -> bytes:
    data = records(table)
    if lines:
        return "\n".join(json.dumps(r, ensure_ascii=False) for r in data).encode()
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def parquet_bytes(table: Sequence[Row]) -> bytes:
    """Typed columns: date32, a dictionary, decimal128."""
    columns = list(zip(*table, strict=True))
    out = io.BytesIO()
    pq.write_table(
        pa.table(
            {
                "date": pa.array(columns[0], pa.date32()),
                "product": pa.array(columns[1]).dictionary_encode(),
                "region": pa.array(columns[2]),
                "quantity": pa.array(columns[3], pa.int32()),
                "price": pa.array(columns[4], pa.decimal128(12, 2)),
                "status": pa.array(columns[5]),
            }
        ),
        out,
    )
    return out.getvalue()


def revenue(table: Sequence[Row], year: int, month: int) -> Decimal:
    """Kept value of a month, computed without the pipeline."""
    kept = [r for r in table if (r[0].year, r[0].month) == (year, month) and r[5] != "cancelled"]
    return sum((r[3] * r[4] for r in kept), Decimal(0))


# ---- requests --------------------------------------------------------------------------------


def upload(client: TestClient, name: str, data: bytes) -> Response:
    return client.post(f"{API}/ingest/upload", files={"file": (name, data)})


def uploaded(client: TestClient, name: str, data: bytes) -> dict[str, Any]:
    response = upload(client, name, data)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def start(
    client: TestClient,
    up: dict[str, Any],
    name: str | None = None,
    mapping: dict[str, str] | None = None,
    **more: str,
) -> Response:
    return client.post(
        f"{API}/ingest/run",
        json={
            "upload_id": up["upload_id"],
            "workspace_name": name or up["suggested_name"],
            "column_mapping": mapping or up["suggested_mapping"],
            **more,
        },
    )


def finished(client: TestClient, job_id: str, seconds: float = 60) -> dict[str, Any]:
    """The job after it has ended and its working files are removed (that follows the status)."""
    end = time.monotonic() + seconds
    active: set[str] = client.app.state.ingest._active  # type: ignore[attr-defined]
    while time.monotonic() < end:
        body: dict[str, Any] = client.get(f"{API}/ingest/jobs/{job_id}").json()
        if body["status"] in ("succeeded", "failed") and job_id not in active:
            return body
        time.sleep(0.02)
    raise AssertionError(f"job still {body['status']} after {seconds} s")


def load(
    client: TestClient,
    name: str,
    data: bytes,
    workspace: str | None = None,
    mapping: dict[str, str] | None = None,
    **more: str,
) -> dict[str, Any]:
    """Upload and run; returns the finished job."""
    response = start(client, uploaded(client, name, data), workspace, mapping, **more)
    assert response.status_code == 202, response.text
    return finished(client, response.json()["job_id"])


def loaded(client: TestClient, name: str, data: bytes, **more: Any) -> str:
    """Like :func:`load` for a file that must succeed; returns the workspace id."""
    job = load(client, name, data, **more)
    assert job["status"] == "succeeded", job["error"]
    return str(job["workspace_id"])


def error_of(response: Response, status: int) -> dict[str, Any]:
    """The body of a refusal: the one error model, without a path, SQL or a stack trace."""
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    assert set(body) == {"code", "message", "trace_id", "details"}
    for leak in ("Traceback", "SELECT", "duckdb", ":\\\\", "/data/", "read_csv"):
        assert leak not in response.text, leak
    return body


def nums(body: object) -> Iterator[dict[str, Any]]:
    """Every ``{value, explain_key}`` of an answer."""
    if isinstance(body, dict):
        if {"value", "explain_key"} <= set(body):
            yield body
        else:
            for v in body.values():
                yield from nums(v)
    elif isinstance(body, list):
        for v in body:
            yield from nums(v)


def explain_path(key: str) -> str:
    """The TestClient decodes a path once more than uvicorn (see test_api_surface)."""
    return f"{API}/lineage/explain/{quote(quote(key, safe=''), safe='')}"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
