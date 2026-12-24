"""E6: the platform on a real booking file of another domain (KB §7, universality check).

The file is the Hotel Booking Demand data set (Antonio, de Almeida, Nunes, "Hotel booking demand
datasets", Data in Brief 22, 2019, https://doi.org/10.1016/j.dib.2018.11.126), taken as published
by TidyTuesday at a pinned commit. It is downloaded by hand and is not part of the repository.

The script asks a running API (started here, on a free localhost port) about the published
database of the ``hotel_bookings`` profile and records what it answers: the profile of the data,
the findings of the quality gate, the LMDI residual over every pair of months (previous month and
same month a year earlier, the whole file and each hotel, both zero modes) and over the chain of
all months, the time of one decomposition request over real HTTP, the lineage graph and the blast
radius of all error rules, what the unavailable functions answer, and whether the code of the
platform names anything of the hotel domain (:func:`domain_words`).

Run, after ``kpitree-etl flat --profile hotel_bookings --source <csv>``::

    uv run python experiments/e6_hotel_bookings.py

``KPITREE_ANALYTIC_DB`` chooses the database directory, as for the API. The result
``e6_hotel_bookings`` is written by :mod:`_store` (last run and dated copy). Real data.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import httpx
from _store import ROOT, provenance, source_line, store
from api_latency import _free_port, _start, _wait

from kpitree.common.settings import Settings

PROFILE = "hotel_bookings"
SOURCE_URL = (
    "https://raw.githubusercontent.com/rfordatascience/tidytuesday/"
    "d75aaa0d31596ad6487ae0db20138067d301e031/data/2020/2020-02-11/hotels.csv"
)
STEM = "e6_hotel_bookings"
#: Words of the hotel domain that the platform must take from the profile. The generator is left
#: out: it can fit its demand shapes to this very data set (KB §3.8) and is no part of the profile.
DOMAIN = re.compile(r"hotel|room_type|is_canceled|stays_in|arrival_date", re.IGNORECASE)
CODE = ("src/kpitree", "web/src")
NOT_PLATFORM = ("src/kpitree/generator/", "web/src/test/", "web/src/api/generated/")
ZERO_MODES = ("entry_exit", "delta")
#: A well-formed request of another profile: only the capability can refuse it.
SURFACE = {"x": {"lever": "price", "key": "*"}, "y": {"lever": "demand", "key": "*"}}


def add_months(day: date, n: int) -> date:
    """First day of the month ``n`` months after ``day``."""
    total = day.year * 12 + day.month - 1 + n
    return date(total // 12, total % 12 + 1, 1)


def pairs(first: date, end: date) -> list[tuple[str, date, date]]:
    """``(kind, base month, comparison month)`` for every pair inside ``[first, end)``."""
    found = []
    month = first
    while month < end:
        for kind, back in (("previous_month", 1), ("same_month_last_year", 12)):
            base = add_months(month, -back)
            if base >= first:
                found.append((kind, base, month))
        month = add_months(month, 1)
    return found


def get(client: httpx.Client, path: str, **params: str) -> dict[str, Any]:
    """A successful answer of the API for the hotel profile."""
    response = client.get(f"/api/v1{path}", params={"profile": PROFILE, **params})
    response.raise_for_status()
    body: dict[str, Any] = response.json()
    return body


def decompose(client: httpx.Client, meta: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Every comparison of two months, and how long each request took."""
    span = meta["data_span"]
    first = date.fromisoformat(span["first_month"])
    end = date.fromisoformat(span["months_end"])
    hotels = next(d for d in meta["dimensions"] if d["id"] == "hotel")["values"]
    scopes: list[dict[str, list[str]]] = [{}, *({"hotel": [h]} for h in hotels)]
    seconds: list[float] = []
    relative: list[float] = []
    absolute: list[float] = []
    entered: dict[str, int] = dict.fromkeys(ZERO_MODES, 0)
    largest_change = 0.0
    for scope in scopes:
        for _kind, base, month in pairs(first, end):
            for mode in ZERO_MODES:
                params = {
                    "metric_id": "revenue",
                    "base_from": base.isoformat(),
                    "base_to": add_months(base, 1).isoformat(),
                    "period_from": month.isoformat(),
                    "period_to": add_months(month, 1).isoformat(),
                    "zero_mode": mode,
                }
                if scope:
                    params["filters"] = json.dumps(scope)
                start = time.perf_counter()
                body = get(client, "/decomposition", **params)
                seconds.append(time.perf_counter() - start)
                relative.append(abs(body["relative_residual"]["value"]))
                absolute.append(abs(body["residual"]["value"]))
                largest_change = max(largest_change, abs(body["change"]["value"]))
                entered[mode] += any(
                    s["kind"] == "entry_exit" and s["value"]["value"] != 0 for s in body["steps"]
                )
    ordered = sorted(seconds)
    lmdi = {
        "comparisons": len(seconds),
        "scopes": ["all", *hotels],
        "month_pairs": len(pairs(first, end)),
        "zero_modes": list(ZERO_MODES),
        "max_relative_residual": max(relative),
        "max_absolute_residual": max(absolute),
        "largest_change": largest_change,
        "comparisons_with_entry_exit": entered,
    }
    latency = {
        "median_us": statistics.median(seconds) * 1e6,
        "p95_us": ordered[round(0.95 * (len(ordered) - 1))] * 1e6,
        "max_us": ordered[-1] * 1e6,
        "requests": len(seconds),
    }
    return lmdi, latency


def chain(client: httpx.Client, meta: dict[str, Any]) -> dict[str, Any]:
    """The effects of every month against the one before, summed over all complete months."""
    span = meta["data_span"]
    period = {"period_from": span["first_month"], "period_to": span["months_end"]}
    body = get(client, "/decomposition/bridge", metric_id="revenue", **period)
    totals = body["totals"]
    scale = abs(totals["base_value"]["value"]) + abs(totals["comparison_value"]["value"])
    return {
        "steps": len(body["steps"]),
        "change": totals["change"]["value"],
        "relative_error": abs(totals["residual"]["value"]) / scale,
    }


def lineage(client: httpx.Client, quality: dict[str, Any]) -> dict[str, Any]:
    """The lineage graph and what all error rules of the profile hold back."""
    graph = get(client, "/lineage")
    rules = [r["code"] for r in quality["rules"] if r["severity"] == "error"]
    response = client.get(
        "/api/v1/lineage/blast-radius", params={"profile": PROFILE, "rules": rules}
    )
    response.raise_for_status()
    blast = response.json()["blast"]
    return {
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "layers": graph["layers"],
        "blast_radius": {
            "rules": rules,
            "totals": {k: v and v["value"] for k, v in blast["totals"].items()},
            "nodes_by_status": {
                status: sum(n["status"] == status for n in blast["nodes"])
                for status in sorted({n["status"] for n in blast["nodes"]})
            },
            "edges_affected": sum(e["affected"] for e in blast["edges"]),
            "metrics": {
                m["id"]: {
                    "effect": m["effect"],
                    "base": m["base"]["value"],
                    "phantom": m["value"] and m["value"]["value"],
                    "share": m["share"] and m["share"]["value"],
                }
                for m in blast["metrics"]
            },
        },
    }


def domain_words() -> dict[str, Any]:
    """Lines of the platform's code that name something of the hotel domain."""
    files, hits = 0, []
    for root in CODE:
        for path in sorted((ROOT / root).rglob("*")):
            name = path.relative_to(ROOT).as_posix()
            if path.suffix not in {".py", ".sql", ".ts", ".tsx"} or ".test." in name:
                continue
            if name.startswith(NOT_PLATFORM):
                continue
            files += 1
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if DOMAIN.search(line):
                    hits.append(f"{name}:{number}: {line.strip()}")
    return {"pattern": DOMAIN.pattern, "files": files, "hits": hits}


def refused(
    client: httpx.Client, method: str, path: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    """What a function the profile does not have answers."""
    response = client.request(
        method, f"/api/v1{path}", params={"profile": PROFILE}, json=body or {}
    )
    return {"status": response.status_code, "code": response.json().get("code")}


def measure(client: httpx.Client, database: Path) -> dict[str, Any]:
    """Everything E6 records, from the published database and the API on it."""
    with duckdb.connect(str(database), read_only=True) as con:
        etl = dict(con.execute("SELECT key, value FROM etl_meta").fetchall())
        totals = con.execute(
            "SELECT sum(revenue)::DOUBLE, sum(units_sold), sum(bookings_count), "
            "sum(cancelled_count) FROM gold_kpi_daily"
        ).fetchone()
    assert totals is not None
    meta = get(client, "/meta/schema")
    quality = get(client, "/quality/summary")
    lmdi, latency = decompose(client, meta)

    last = date.fromisoformat(meta["data_span"]["last_month"])
    months = {
        "base_from": add_months(last, -12).isoformat(),
        "base_to": add_months(last, -11).isoformat(),
        "period_from": last.isoformat(),
        "period_to": add_months(last, 1).isoformat(),
    }
    latest = get(client, "/decomposition", metric_id="revenue", **months)
    methods = get(client, "/decomposition/compare", metric_id="revenue", **months)["methods"]
    explained = get(client, f"/lineage/explain/{latest['change']['explain_key']}")

    batch = quality["selected"]
    rows = int(batch["rows_in"]["value"])
    quarantined = int(batch["rows_quarantined"]["value"])
    warned = int(batch["rows_warned"]["value"])
    return {
        "experiment": "E6",
        "profile": PROFILE,
        "data": "Real data",
        "run_id": etl["run_id"],
        "dataset": {
            "name": "Hotel Booking Demand (Antonio, de Almeida, Nunes 2019)",
            "source_url": SOURCE_URL,
            "source_sha256": etl["source_sha256"],
            "rows": rows,
            "first_arrival": etl["first_date"],
            "last_arrival": etl["as_of"],
            "complete_months": meta["data_span"],
            "currency": meta["currency"]["code"],
            "dimensions": {d["id"]: len(d["values"]) for d in meta["dimensions"]},
            "metrics": [m["id"] for m in meta["metrics"]],
            "factors": [f["id"] for f in meta["factors"]],
            "revenue_total": totals[0],
            "room_nights_total": int(totals[1]),
            "stays_total": int(totals[2]),
            "cancelled_total": int(totals[3]),
        },
        "dq": {
            "rows_quarantined": quarantined,
            "rows_warned": warned,
            "quarantine_share": quarantined / rows,
            "health_score": quality["health"]["score"]["value"],
            "rules": {
                r["code"]: {
                    "name": r["name"],
                    "severity": r["severity"],
                    "rows": int(r["rows"]["value"]),
                }
                for r in quality["rules"]
            },
        },
        "lmdi": lmdi | {"chain": chain(client, meta)},
        "latency": latency,
        "lineage": lineage(client, quality),
        "capabilities": {k: v for k, v in meta["capabilities"].items() if isinstance(v, bool)},
        "domain_words_in_code": domain_words(),
        "latest_year_on_year": {
            **months,
            "base_value": latest["base_value"]["value"],
            "comparison_value": latest["comparison_value"]["value"],
            "effects": {s["id"]: s["value"]["value"] for s in latest["steps"]},
            "methods": {
                m["method"]: {
                    "relative_residual": m["relative_residual"]["value"],
                    "order_spread": m["order_spread"]["value"],
                }
                for m in methods
            },
        },
        "explain": {
            "queries": len(explained["queries"]),
            "lineage_steps": len(explained["lineage"]),
        },
        "unavailable": {
            "whatif_simulate": refused(client, "POST", "/whatif/simulate"),
            "whatif_surface": refused(client, "POST", "/whatif/surface", SURFACE),
            "whatif_backtest": refused(client, "GET", "/whatif/backtest"),
            "audit_pit": refused(client, "GET", "/audit/pit"),
        },
        **provenance(),
    }


def markdown(report: dict[str, Any]) -> str:
    """The report for a reader."""
    data, dq, lmdi, latency = (report[k] for k in ("dataset", "dq", "lmdi", "latency"))
    latest = report["latest_year_on_year"]
    graph, words = report["lineage"], report["domain_words_in_code"]
    blast = graph["blast_radius"]
    lines = [
        "# E6: universality on real data (hotel bookings)",
        "",
        f"Real data. Run `{report['run_id']}` at {report['run_at']} on "
        f"{report['environment']['platform']}, Python {report['environment']['python']}.",
        "",
        source_line(report),
        "",
        "## Data set",
        "",
        f"- {data['name']}: <{data['source_url']}>",
        f"- SHA-256 `{data['source_sha256']}`",
        f"- {data['rows']:,} rows, arrivals {data['first_arrival']} to {data['last_arrival']}",
        f"- Dimensions (number of values): {data['dimensions']}",
        f"- Metrics {data['metrics']}, factors {data['factors']}, currency {data['currency']}",
        f"- Revenue {data['revenue_total']:,.2f}; room nights {data['room_nights_total']:,}; "
        f"stays {data['stays_total']:,}; cancelled {data['cancelled_total']:,}",
        "",
        "## Data quality",
        "",
        f"Quarantined {dq['rows_quarantined']:,} rows ({dq['quarantine_share']:.3%}), "
        f"warned {dq['rows_warned']:,}; health score {dq['health_score']:.4f}.",
        "",
        "| Rule | Severity | Name | Rows |",
        "|---|---|---|---|",
        *(
            f"| {code} | {r['severity']} | {r['name']} | {r['rows']:,} |"
            for code, r in dq["rules"].items()
        ),
        "",
        "## LMDI and latency",
        "",
        f"{lmdi['comparisons']} decompositions of revenue ({lmdi['month_pairs']} month pairs, "
        f"scopes {lmdi['scopes']}, zero modes {lmdi['zero_modes']}).",
        f"Largest relative residual {lmdi['max_relative_residual']:.2e}, largest absolute "
        f"residual {lmdi['max_absolute_residual']:.2e} {data['currency']}. Comparisons with a "
        f"non-zero entry/exit term: {lmdi['comparisons_with_entry_exit']}.",
        f"One request over HTTP: median {latency['median_us'] / 1000:.1f} ms, p95 "
        f"{latency['p95_us'] / 1000:.1f} ms, max {latency['max_us'] / 1000:.1f} ms.",
        f"Chain over {lmdi['chain']['steps']} months: the effects add up to the change with a "
        f"relative error of {lmdi['chain']['relative_error']:.2e}.",
        "",
        "## Lineage and blast radius",
        "",
        f"Lineage graph: {graph['nodes']} nodes, {graph['edges']} edges, layers "
        f"{', '.join(graph['layers'])}.",
        f"All error rules off ({', '.join(blast['rules'])}): {blast['totals']['rows']:,.0f} rows "
        f"would pass, {blast['totals']['rows_counted']:,.0f} of them would count, "
        f"{blast['totals']['rows_unvalued']:,.0f} without a usable amount, "
        f"{blast['edges_affected']} edges affected, nodes by status {blast['nodes_by_status']}.",
        "Effect on the metrics: "
        + "; ".join(
            f"{k} {m['effect']}, phantom "
            + ("not valued" if m["phantom"] is None else f"{m['phantom']:,.2f} {data['currency']}")
            for k, m in blast["metrics"].items()
        )
        + ".",
        "",
        f"## Latest year on year ({latest['base_from']} to {latest['period_from']})",
        "",
        f"Revenue {latest['base_value']:,.2f} to {latest['comparison_value']:,.2f}. Effects: "
        + ", ".join(f"{k} {v:+,.2f}" for k, v in latest["effects"].items())
        + ".",
        "",
        "| Method | Relative residual | Spread over factor orders |",
        "|---|---|---|",
        *(
            f"| {name} | {m['relative_residual']:.2e} | {m['order_spread']:.2e} |"
            for name, m in latest["methods"].items()
        ),
        "",
        "## Functions the profile does not have",
        "",
        f"Capabilities: {report['capabilities']}.",
        "",
        *(
            f"- {name}: HTTP {r['status']} `{r['code']}`"
            for name, r in report["unavailable"].items()
        ),
        "",
        "## Domain words in the code of the platform",
        "",
        f"`{words['pattern']}` in {words['files']} files of {', '.join(CODE)} (tests, generated types and "
        f"the data generator left out): {len(words['hits'])} lines.",
        *(f"- `{h}`" for h in words["hits"]),
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    """CLI entry point."""
    settings = Settings()
    database = settings.analytic_path(PROFILE)
    if not database.is_file():
        raise SystemExit(f"no published database of {PROFILE}: run `kpitree-etl flat` first")
    port = _free_port()
    proc = _start(settings.analytic_db, settings.app_state_db, port)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
            _wait(client, proc)
            report = measure(client, database)
    finally:
        proc.terminate()
        proc.wait(timeout=15)
    text = markdown(report)
    print(text)
    print(f"-> {store(STEM, report, text)}")


if __name__ == "__main__":
    main()
