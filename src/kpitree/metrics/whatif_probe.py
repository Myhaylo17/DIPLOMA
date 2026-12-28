"""Whether the What-If can be used on uploaded data (ADR-0026).

The simulator needs a reaction of the quantity to the price that can be estimated. For the shipped
data sets that is known; for an uploaded one it is tried once, right after the database is
published. If it does not work, the page is switched off with the reason in words.
"""

from __future__ import annotations

import logging
from typing import Final

import duckdb
import numpy as np

from kpitree.common.db import fetch_one
from kpitree.common.errors import KpiTreeError
from kpitree.common.sql import ident
from kpitree.metrics.backtest import resolve_horizon, run_backtest
from kpitree.metrics.models import Catalog
from kpitree.metrics.whatif import ALL, FittedModel, WhatIfRequest, fit_model, simulate_scenario

log = logging.getLogger("kpitree.metrics")
MIN_MONTHS: Final = 12  # less than a year cannot tell a season from a reaction to the price
MAX_MATRIX: Final = 5_000_000  # numbers in the regression matrix (40 MB); it is fitted in the API
MIN_PRICE_RANGE: Final = 0.01  # log points; below it every price is practically the same
NOT_IDENTIFIED: Final = (
    "the reaction of the quantity to the price cannot be estimated from these data. It takes "
    "several segments whose prices change at different times."
)
SAME_PRICE: Final = (
    "the prices hardly change, so the data do not show how the quantity reacts to them."
)


def _size_reason(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> str | None:
    """A reason that can be told without a fit: too little or too much data, or a clash."""
    profile = catalog.profile
    assert profile.whatif is not None
    table = ident(profile.source.monthly.table)
    columns = [ident(profile.dimensions[d].column) for d in profile.segment_by]
    row = fetch_one(
        con,
        f"SELECT count(*), count(DISTINCT period), count(DISTINCT ({', '.join(columns)})), "
        f"count(*) FILTER (WHERE {columns[0]} = $all) FROM {table}",
        {"all": ALL},
    )
    assert row is not None
    cells, months, segments, clash = (int(n) for n in row)
    if months < MIN_MONTHS:
        return (
            f"the file has {months} complete months, and at least {MIN_MONTHS} are needed to "
            "estimate how the quantity reacts to the price."
        )
    if cells * (2 * segments + months) > MAX_MATRIX:
        return (
            f"there are {segments:,} combinations of segments, which is too many for the estimate."
        )
    if clash:
        return f"a segment is named '{ALL}', which stands for all segments in the simulator."
    # By segment, the largest average price of a month over the smallest one.
    spread = fetch_one(
        con,
        "SELECT max(_high / _low) FROM (SELECT max(_price) AS _high, min(_price) AS _low FROM ("
        f"SELECT {', '.join(columns)}, CAST(revenue AS DOUBLE) / units_sold AS _price "
        f"FROM {table} WHERE units_sold > 0 AND revenue > 0) GROUP BY {', '.join(columns)})",
    )
    if spread is None or spread[0] is None or float(spread[0]) < 1 + MIN_PRICE_RANGE:
        return SAME_PRICE
    return None


def _fit_reason(model: FittedModel) -> str | None:
    fit = model.fit
    if not (np.isfinite(fit.estimate).all() and np.isfinite(fit.cov).all()):
        return NOT_IDENTIFIED
    if not (np.diag(fit.cov) > 0).all():
        return NOT_IDENTIFIED
    if float(np.max(fit.log_price_high - fit.log_price_low)) < MIN_PRICE_RANGE:
        return SAME_PRICE
    return None


def unavailable_reason(con: duckdb.DuckDBPyConnection, catalog: Catalog) -> str | None:
    """Try the estimate, two scenarios and the backtest; ``None`` when they work, else the end of a
    sentence.

    ``catalog`` has What-If switched on.
    """
    try:
        reason = _size_reason(con, catalog)
        if reason is not None:
            return reason
        model = fit_model(con, catalog)
        reason = _fit_reason(model)
        if reason is not None:
            return reason
        for levers in ({}, {"price": {ALL: 0.1}}):
            result = simulate_scenario(con, catalog, WhatIfRequest(levers=levers), model)
            if not np.isfinite([result.revenue.baseline, result.revenue.point]).all():
                return NOT_IDENTIFIED
        checked = run_backtest(con, catalog, resolve_horizon(con, catalog, None), {})
        if checked.detail is not None:
            bounds = [x for e in checked.detail.elasticity for x in (e.low, e.hindsight_low)]
            if not np.isfinite(bounds).all():
                return NOT_IDENTIFIED
    except KpiTreeError as exc:
        log.info("no What-If for an upload", extra={"error": str(exc)})
        return NOT_IDENTIFIED
    except Exception:  # whatever the data did, the other pages work without the simulator
        log.exception("the What-If check of an upload failed")
        return NOT_IDENTIFIED
    return None
