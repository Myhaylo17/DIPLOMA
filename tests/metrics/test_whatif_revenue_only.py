"""What-If on a profile without capacity and costs, on a flat file (KB §3.12: revenue only).

The shipped hotel profile keeps the simulator off, because its rate is set together with demand.
The revenue-only path of the engine is proven on a variant of that profile and on a made-up file
whose volume falls when the rate rises.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from _support import FLAT_PROFILE, PROFILES, REGISTRY, make_settings
from kpitree.common import db
from kpitree.common.errors import RequestError
from kpitree.etl.flat import run_flat
from kpitree.metrics.models import Catalog, load_profile, load_registry
from kpitree.metrics.whatif import WhatIfRequest, fit_model, simulate_scenario, unmeasured_of

HEADER = (
    "hotel,is_canceled,arrival_date_year,arrival_date_month,arrival_date_day_of_month,"
    "stays_in_weekend_nights,stays_in_week_nights,adults,children,babies,reserved_room_type,adr"
)
MONTHS = [
    (y, m) for y in (2016, 2017) for m in ("January", "February", "March", "April", "May", "June")
]


def _bookings(path: Path) -> None:
    """Two hotels and two room types, 12 months: a dearer month sells fewer nights."""
    rows = []
    for i, (year, month) in enumerate(MONTHS):
        for j, hotel in enumerate(("City Hotel", "Resort Hotel")):
            for k, room in enumerate(("A", "D")):
                step = (i * 3 + j * 5 + k * 7) % 4  # moves differently in every segment
                price = 80 + 10 * step
                for n in range(8 - step):
                    day = 2 + n * 3
                    rows.append(f"{hotel},0,{year},{month},{day},0,2,2,0,0,{room},{price}.00,7")
    # A last arrival on the last day of June completes that month.
    rows.append("City Hotel,0,2017,June,30,0,1,2,0,0,A,90.00,7")
    path.write_text("\n".join([HEADER + ",lead_time", *rows]) + "\n", encoding="utf-8")


def _revenue_only_whatif() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(
        (PROFILES / f"{FLAT_PROFILE}.yaml").read_text(encoding="utf-8")
    )
    data["capabilities"]["whatif"] = True
    data["whatif"] = {
        "baseline_months": 6,
        "n_draws": 200,
        "elasticity": {"quantity": "rented_days", "revenue": "revenue", "group_by": "room_type"},
        "levers": {
            "price": {
                "label": "ADR change",
                "kind": "price",
                "by": "room_type",
                "min": -0.3,
                "max": 0.3,
                "step": 0.01,
                "affects": ["revenue"],
            }
        },
    }
    return data


def test_revenue_only_scenario_on_a_flat_file(tmp_path: Path) -> None:
    source = tmp_path / "bookings.csv"
    _bookings(source)
    settings = make_settings(tmp_path).model_copy(update={"profiles_dir": PROFILES})
    result = run_flat(FLAT_PROFILE, source, settings=settings)
    assert result.rows_quarantined == 0

    profile = tmp_path / "variant.yaml"
    profile.write_text(yaml.safe_dump(_revenue_only_whatif()), encoding="utf-8")
    catalog = Catalog(load_registry(REGISTRY), load_profile(profile))

    con = db.connect(result.database, read_only=True, settings=settings)
    try:
        model = fit_model(con, catalog)
        flat = simulate_scenario(con, catalog, WhatIfRequest(), model)
        dearer = simulate_scenario(con, catalog, WhatIfRequest(levers={"price": {"*": 0.1}}), model)
        with pytest.raises(RequestError, match="unknown lever"):
            simulate_scenario(con, catalog, WhatIfRequest(levers={"costs": {"*": 0.1}}), model)
    finally:
        con.close()

    assert flat.profit is None and flat.fan_profit is None
    assert flat.revenue.point == pytest.approx(0.0, abs=1e-6)
    assert all(e < 0 for e in model.fit.estimate)
    assert dearer.revenue.baseline == pytest.approx(flat.revenue.baseline)
    assert dearer.revenue.point != pytest.approx(0.0, abs=1.0)
    assert dearer.profit is None
    assert all(bar.profit_low is None and bar.profit_high is None for bar in dearer.tornado)
    assert flat.robustness == () and flat.unmeasured is None
    assert dearer.robustness != ()
    assert dearer.unmeasured == unmeasured_of(dearer.robustness)
