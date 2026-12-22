"""Calibrate demand shapes from real files that the human placed locally (never downloads).

Only *shapes* are used: Munich is free-floating car sharing (trips of minutes to hours) and the
Hotel Booking data is hotel data, so levels are never transferred. Every fitted group records
``source: real``, the dataset and the rows used; anything not fitted stays ``assumed``.

Inputs (all optional):
    * Munich trips (Parquet, column ``starttime``): hourly profile, weekday index and, when the
      data cover all twelve calendar months, the monthly seasonality index.
    * Hotel Booking (CSV, columns ``lead_time``, ``is_canceled``, ``arrival_date_month``):
      lognormal lead time and the logistic cancellation curve; seasonality from the arrival month
      when Munich does not cover a full year.
    * Cornell listings and Getaround: not implemented, because their column layout is
      unverified. Class shares stay ``assumed``; the file is only checked for existence.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from kpitree.common import db
from kpitree.common.errors import ConfigError

MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
MIN_ROWS = 500


def _provenance(dataset: Path, rows: int) -> dict[str, Any]:
    return {
        "source": "real",
        "dataset": dataset.name,
        "rows_used": int(rows),
        "date": date.today().isoformat(),
    }


def _parquet_glob(path: Path) -> str:
    if path.is_dir():
        return (path / "**" / "*.parquet").as_posix()
    return path.as_posix()


def _smooth(monthly: Any) -> list[float]:
    """Mean-one monthly index smoothed with a circular (1, 2, 1) / 4 kernel."""
    values = np.asarray(monthly, dtype=float)
    smoothed = 0.25 * np.roll(values, 1) + 0.5 * values + 0.25 * np.roll(values, -1)
    return [round(float(x), 4) for x in smoothed / smoothed.mean()]


def _need(path: Path, label: str) -> None:
    if not path.exists():
        raise ConfigError(f"{label} file not found", file=str(path))


def fit_munich(path: Path) -> dict[str, Any]:
    """Fit from Munich trips; unreadable files raise :class:`ConfigError`."""
    try:
        return _fit_munich(path)
    except duckdb.Error as exc:
        raise ConfigError("cannot read munich trips", file=str(path), error=str(exc)) from exc


def _fit_munich(path: Path) -> dict[str, Any]:
    """Hourly profile, weekday index and (if a full year is present) seasonality from trips."""
    _need(path, "munich")
    con = db.connect()
    try:
        cols = {
            r[0]
            for r in con.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)", [_parquet_glob(path)]
            ).fetchall()
        }
        if "starttime" not in cols:
            raise ConfigError(
                "munich trips lack the 'starttime' column", file=str(path), columns=sorted(cols)
            )
        rows = con.execute(
            "SELECT count(*) FROM read_parquet(?) WHERE starttime IS NOT NULL",
            [_parquet_glob(path)],
        ).fetchone()
        n = int(rows[0]) if rows else 0
        if n < MIN_ROWS:
            raise ConfigError(
                "too few trips to calibrate", file=str(path), rows=n, minimum=MIN_ROWS
            )
        hourly = np.zeros(24)
        for h, c in con.execute(
            "SELECT hour(starttime), count(*) FROM read_parquet(?) GROUP BY 1",
            [_parquet_glob(path)],
        ).fetchall():
            hourly[int(h)] = c
        weekday = np.zeros(7)
        for d, c in con.execute(
            "SELECT isodow(starttime) - 1, count(*) FROM read_parquet(?) GROUP BY 1",
            [_parquet_glob(path)],
        ).fetchall():
            weekday[int(d)] = c
        # Trips per observed day, so that uneven coverage (15 months of data) does not
        # double-count some calendar months.
        monthly = np.zeros(12)
        for m, c, days in con.execute(
            "SELECT month(starttime) - 1, count(*), count(DISTINCT CAST(starttime AS DATE)) "
            "FROM read_parquet(?) GROUP BY 1",
            [_parquet_glob(path)],
        ).fetchall():
            monthly[int(m)] = c / max(int(days), 1)
    finally:
        con.close()
    prov = _provenance(path, n)
    out: dict[str, Any] = {
        "hourly_pickup": {**prov, "value": (hourly / hourly.sum() * 24).round(4).tolist()},
        "weekday": {**prov, "value": (weekday / weekday.mean()).round(4).tolist()},
    }
    if (monthly > 0).all():
        out["seasonality"] = {**prov, "value": _smooth(monthly)}
    return out


def fit_hotel(path: Path) -> dict[str, Any]:
    """Fit from Hotel Booking; unreadable files raise :class:`ConfigError`."""
    try:
        return _fit_hotel(path)
    except duckdb.Error as exc:
        raise ConfigError("cannot read hotel bookings", file=str(path), error=str(exc)) from exc


def _fit_hotel(path: Path) -> dict[str, Any]:
    """Lognormal lead time, logistic cancellation curve and arrival-month seasonality."""
    import statsmodels.api as sm

    _need(path, "hotel")
    con = db.connect()
    try:
        cols = {
            r[0]
            for r in con.execute(
                "DESCRIBE SELECT * FROM read_csv_auto(?)", [path.as_posix()]
            ).fetchall()
        }
        missing = {"lead_time", "is_canceled"} - cols
        if missing:
            raise ConfigError(
                "hotel file lacks required columns", file=str(path), missing=sorted(missing)
            )
        data = con.execute(
            "SELECT CAST(lead_time AS DOUBLE), CAST(is_canceled AS DOUBLE) FROM read_csv_auto(?) "
            "WHERE lead_time IS NOT NULL AND is_canceled IS NOT NULL",
            [path.as_posix()],
        ).fetchnumpy()
        arrival = None
        if "arrival_date_month" in cols:
            arrival = con.execute(
                "SELECT arrival_date_month, count(*) FROM read_csv_auto(?) GROUP BY 1",
                [path.as_posix()],
            ).fetchall()
    finally:
        con.close()
    lead = next(iter(data.values()))
    canceled = list(data.values())[1]
    n = len(lead)
    if n < MIN_ROWS:
        raise ConfigError(
            "too few hotel rows to calibrate", file=str(path), rows=n, minimum=MIN_ROWS
        )
    positive = lead[lead > 0]
    logs = np.log(positive)
    prov = _provenance(path, n)
    exog = sm.add_constant(np.log1p(lead))
    fit = sm.Logit(canceled, exog).fit(disp=False)
    out: dict[str, Any] = {
        "lead_time": {
            **_provenance(path, len(positive)),
            "median_days": float(np.exp(logs.mean())),
            "sigma": float(logs.std(ddof=1)),
        },
        "cancellation": {
            **prov,
            "intercept": float(fit.params[0]),
            "slope": float(fit.params[1]),
        },
    }
    if arrival:
        counts = {name: 0 for name in MONTHS}
        for name, c in arrival:
            if name in counts:
                counts[name] = int(c)
        values = np.array([counts[m] for m in MONTHS], dtype=float)
        if (values > 0).all():
            out["hotel_seasonality"] = {**prov, "value": _smooth(values)}
    return out


def calibrate(
    *,
    munich: Path | None,
    hotel: Path | None,
    cornell: Path | None,
    out: Path,
) -> dict[str, str]:
    """Fit what the supplied files allow and write ``calibration.json``.

    Returns:
        ``group -> source`` for every group written (``real``) plus notes for skipped inputs.
    """
    result: dict[str, Any] = {}
    notes: dict[str, str] = {}
    if munich is not None:
        result.update(fit_munich(munich))
    if hotel is not None:
        fitted = fit_hotel(hotel)
        seasonality = fitted.pop("hotel_seasonality", None)
        result.update(fitted)
        if seasonality is not None and "seasonality" not in result:
            result["seasonality"] = seasonality
    if cornell is not None:
        _need(cornell, "cornell")
        notes["cornell"] = "file found; column layout unverified, class shares stay assumed"
    if not result:
        raise ConfigError("nothing to calibrate: pass --munich and/or --hotel")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    return {**{k: str(v["source"]) for k, v in result.items()}, **notes}
