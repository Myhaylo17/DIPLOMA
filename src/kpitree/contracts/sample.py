"""The sample file of the ingest wizard: a small synthetic table, the same on every call.

24 complete months of four products in three regions. The price of each product and region moves
from month to month and the quantity answers with a constant elasticity, so the What-If of the
resulting workspace has something to estimate. A few rows are defective on purpose: they show what
the data-quality gate does.
"""

from __future__ import annotations

import math
import random
from calendar import monthrange
from datetime import date
from functools import cache
from typing import Final

SEED: Final = 20260
MONTHS: Final = 24
FIRST_YEAR: Final = 2024
ROWS_PER_CELL: Final = 5
ELASTICITY: Final = -1.3
HEADER: Final = "date,product,region,quantity,price,status"
_PRODUCTS: Final = (
    ("Alpha", 42.0, 60),
    ("Beta", 65.0, 45),
    ("Gamma", 88.0, 30),
    ("Delta", 25.0, 90),
)
_REGIONS: Final = (("North", 1.0, 1.1), ("Centre", 1.08, 1.6), ("South", 0.95, 0.8))
DEFECTIVE: Final = (
    "2024-02-30,Alpha,North,3,41.90,completed",  # no such day
    "15/03/2024,Beta,South,2,63.10,completed",  # another format
    "2204-05-06,Gamma,North,1,88.00,completed",  # mistyped year
    "2024-06-11,,Centre,4,46.20,completed",  # no product
    "2024-08-19,Delta,South,0,24.10,completed",  # nothing sold
    "2024-10-02,Alpha,Centre,5,-45.00,completed",  # negative price
    "2025-01-23,Beta,North,2,n/a,completed",  # no number
    "2025-04-14,Gamma,South,3,83.40,unknown",  # no such status
)


def _normal(rng: random.Random) -> float:
    """A standard normal draw from ``random()`` alone, whose sequence Python guarantees."""
    return math.sqrt(-2 * math.log(1 - rng.random())) * math.cos(2 * math.pi * rng.random())


@cache
def sample_csv() -> str:
    """Text of the sample file (synthetic; no real data)."""
    rng = random.Random(SEED)
    rows: list[tuple[date, str]] = []
    for m in range(MONTHS):
        year, month = FIRST_YEAR + m // 12, m % 12 + 1
        days = monthrange(year, month)[1]
        season = 1 + 0.15 * math.sin(2 * math.pi * (month - 4) / 12)
        for product, price, units in _PRODUCTS:
            for region, price_level, size in _REGIONS:
                move = 0.09 * _normal(rng)
                noise = 0.04 * _normal(rng)
                quantity = units * size * season * math.exp(ELASTICITY * move + noise)
                paid = price * price_level * math.exp(move)
                for i in range(ROWS_PER_CELL):
                    # The first and the last row of a cell keep every month complete.
                    day = 1 if i == 0 else days if i == 1 else 1 + int(rng.random() * days)
                    sold = max(1, round(quantity / ROWS_PER_CELL) + i - 2)  # no two rows alike
                    status = "cancelled" if i > 1 and rng.random() < 0.08 else "completed"
                    when = date(year, month, day)
                    rows.append((when, f"{when},{product},{region},{sold},{paid:.2f},{status}"))
    rows.sort(key=lambda r: r[0])
    lines = [text for _, text in rows]
    for i, bad in enumerate(DEFECTIVE, start=1):
        lines.insert(i * len(lines) // (len(DEFECTIVE) + 1), bad)
    lines.insert(len(lines) // 2, lines[len(lines) // 2])  # one row twice
    return "\n".join([HEADER, *lines]) + "\n"
