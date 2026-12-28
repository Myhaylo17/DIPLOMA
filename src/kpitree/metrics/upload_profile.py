"""The profile of an uploaded file, built from the column mapping the user confirmed (ADR-0026).

The profile is made as data and validated like every other profile; its YAML is a dump of that, so
no text of a user is ever pasted into a template. Names that reach SQL come from normalized headers
or are the names of this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

import yaml

from kpitree.common.values import DateFormat, Decimal
from kpitree.contracts.ingest import INTERNAL_NAMES, normalize
from kpitree.contracts.upload import CURRENCIES, status_words
from kpitree.metrics.models import Profile, Registry

DATA_LABEL: Final = "Uploaded data"
MAX_UNITS: Final = 1_000_000_000  # per row: a million such rows still add up without overflow
MAX_BASELINE_MONTHS: Final = 12
_NAME_LENGTH: Final = 40
WHATIF_PENDING: Final = "What-If is being checked on these data."
WHATIF_NOTICE: Final = (
    "In observed data the price often moves together with demand: it is raised when demand is "
    "high. The estimated reaction to the price may then be wrong, usually too weak."
)
SCD2_NOTE: Final = (
    "The file holds one price per row and no history of price versions, so there is nothing to "
    "audit point in time."
)
_LEFT_OUT: Final = "Quarantined: left out of every total, kept with its reason and original record."
_KEPT: Final = "Kept and flagged: it still counts in every total."
# Aliases of the generated queries, which a segment must not share.
_QUERY_WORDS: Final = frozenset({"month", "period_index", "bucket", "first", "last"})


@dataclass(frozen=True)
class UploadSpec:
    """What the user chose and what the inspection found.

    Attributes:
        workspace_id: Id of the profile.
        name: Name of the workspace, shown as the profile's label.
        columns: ``target id -> header``, already checked.
        source_table: Name of the raw table.
    """

    workspace_id: str
    name: str
    columns: Mapping[str, str]
    date_format: DateFormat
    delimiter: str
    decimal: Decimal
    currency: str
    source_table: str = "uploaded_file"


def _column_names(columns: Mapping[str, str]) -> dict[str, str]:
    """``target id -> name of the column in SQL``: the normalized header where it gives one."""
    names: dict[str, str] = {}
    for target, header in columns.items():
        name = normalize(header)[:_NAME_LENGTH].strip("_")
        if not name or name in names.values() or name in INTERNAL_NAMES:
            name = f"{target}_column"
        names[target] = name
    return names


def _segment_ids(names: Mapping[str, str], registry: Registry) -> dict[str, str]:
    """``target id -> id of the dimension``, distinct and none of the names the queries use."""
    taken = _QUERY_WORDS | set(registry.measures)
    ids: dict[str, str] = {}
    for target in ("segment_1", "segment_2"):
        if target not in names:
            continue
        name = names[target]
        if name.endswith("_column") or name in taken or name in ids.values():
            name = target
        ids[target] = name
    return ids


def _rule(
    code: str, name: str, severity: str, title: str, checks: str, risk: str, **test: Any
) -> dict[str, Any]:
    action = _LEFT_OUT if severity == "error" else _KEPT
    return {
        "code": code,
        "name": name,
        "severity": severity,
        "title": title,
        "checks": checks,
        "risk": risk,
        "action": action,
        **test,
    }


def _rules(names: Mapping[str, str]) -> list[dict[str, Any]]:
    """The rules of an upload, in the order they apply; a code always means the same rule."""
    has_quantity, has_status = "quantity" in names, "status" in names
    money = "amount" if "amount" in names else "price"
    needed = [names[t] for t in ("segment_1", "segment_2") if t in names]
    needed += [*(["units"] if has_quantity else []), "stated_value"]
    whole = " The quantity has to be a whole number." if has_quantity else ""
    rules = [
        _rule(
            "U01",
            "missing_or_unreadable_value",
            "error",
            "Required value is missing or unreadable",
            f"A segment, the quantity or the {money} is empty (also NULL or NA), or is not a "
            f"number.{whole}"
            if has_quantity
            else f"A segment or the {money} is empty (also NULL or NA), or is not a number.",
            "The row could not be placed or valued, so the totals would silently miss it.",
            when={"fields": needed, "op": "is_null"},
        ),
        _rule(
            "U02",
            "unreadable_date",
            "error",
            "Date is missing or not in the chosen format",
            "The date is empty, does not exist, or is written in another way than the format "
            "chosen for the column.",
            "The row could not be assigned to a period.",
            when={"fields": ["event_date"], "op": "is_null"},
        ),
        _rule(
            "U03",
            "implausible_date",
            "error",
            "Date outside 1990 to 2099",
            "The date is before 1 January 1990 or after 31 December 2099.",
            "One mistyped year would stretch the period, and months without data would appear.",
            when={
                "fields": ["event_date"],
                "op": "outside",
                "range": ["1990-01-01", "2099-12-31"],
            },
        ),
        _rule(
            "U04",
            "negative_value",
            "error",
            f"Negative {money}",
            f"The {money} is below zero.",
            "The factors of revenue are only defined for values that are not negative; a refund "
            "would be read as a lower price.",
            when={"fields": ["stated_value"], "op": "lt", "value": 0},
        ),
    ]
    if has_quantity:
        rules += [
            _rule(
                "U05",
                "quantity_not_positive",
                "error",
                "Quantity is not above zero",
                "The quantity is zero or negative.",
                "The row would count although nothing was sold.",
                when={"fields": ["units"], "op": "le", "value": 0},
            ),
            _rule(
                "U06",
                "quantity_too_large",
                "error",
                "Implausibly large quantity",
                f"The quantity is above {MAX_UNITS:,} in one row.",
                "One typing error could move the average price and the mix of a whole segment.",
                when={"fields": ["units"], "op": "gt", "value": MAX_UNITS},
            ),
        ]
    rules.append(
        _rule(
            "U07",
            "value_too_large",
            "error",
            "Value of the row is too large",
            "The row is worth more than 9,999,999,999.99.",
            "Such a value cannot be stored exactly.",
            when={"fields": ["price_total"], "op": "is_null"},
        )
    )
    if has_status:
        rules.append(
            _rule(
                "U08",
                "unknown_status",
                "error",
                "Unknown status",
                "The status is empty or not one of the known words for cancelled and kept rows.",
                "Guessing would count a cancelled row as sold, or leave out a sold one.",
                when={"fields": ["cancelled"], "op": "is_null"},
            )
        )
    rules += [
        _rule(
            "U09",
            "repeated_row",
            "warning",
            "Identical to an earlier row",
            "Every column equals a row that appears earlier in the file.",
            "Could be a copy, which would count the row twice.",
            duplicate=True,
        ),
        _rule(
            "U10",
            "zero_value",
            "warning",
            "Kept row with a value of zero",
            "The row counts and its value is zero.",
            "Free or unpriced units lower the average price.",
            when={"fields": ["price_total"], "op": "eq", "value": 0},
            include_cancelled=False,
        ),
    ]
    return rules


def _ingest(spec: UploadSpec, names: Mapping[str, str], ids: Mapping[str, str]) -> dict[str, Any]:
    section: dict[str, Any] = {
        "kind": "flat_bookings",
        "source_table": spec.source_table,
        "delimiter": spec.delimiter,
        "lenient": True,
        "decimal": spec.decimal,
        "column_mapping": {names[t]: header for t, header in spec.columns.items()},
        "arrival": {"column": names["date"], "format": spec.date_format},
        "units": [names["quantity"]] if "quantity" in names else [],
        "spread": "none",
        "dimensions": {ids[t]: names[t] for t in ids},
        "rules": _rules(names),
    }
    section |= {t: names[t] for t in ("amount", "unit_price") if t in names}
    if "status" in names:
        cancelled, kept = status_words(spec.columns["status"])
        section["cancelled"] = {"column": names["status"], "cancelled": cancelled, "kept": kept}
    return section


def _labels(has_quantity: bool, has_amount: bool) -> dict[str, Any]:
    counted = "Sum of the quantity" if has_quantity else "Number of rows (the file has no quantity)"
    value = "Sum of the amount" if has_amount else "Quantity x price per unit"
    return {
        "measures": {
            "rented_days": {
                "label": "Units",
                "name": "units",
                "unit": "count",
                "description": f"{counted}, without cancelled rows.",
            },
            "revenue": {"label": "Revenue", "description": f"{value}, without cancelled rows."},
            "bookings_count": {
                "label": "Kept rows",
                "name": "kept_rows",
                "description": "Rows that were not cancelled, counted on their date.",
            },
            "cancelled_count": {
                "label": "Cancelled rows",
                "name": "cancelled_rows",
                "description": "Cancelled rows, counted on their date.",
            },
        },
        "factors": {
            "volume": {"label": "Volume", "description": "Units in the period."},
            "demand_mix": {"label": "Mix", "description": "Share of each segment in the units."},
            "price": {
                "label": "Average price",
                "description": "Revenue per unit in the segment.",
            },
        },
    }


def _overview(has_status: bool) -> dict[str, Any]:
    kpis: list[dict[str, Any]] = [
        {"id": "revenue", "label": "Revenue", "unit": "money", "numerator": ["revenue"]},
        {"id": "units", "label": "Units", "unit": "count", "numerator": ["rented_days"]},
        {
            "id": "average_price",
            "label": "Average price",
            "unit": "money",
            "numerator": ["revenue"],
            "denominator": ["rented_days"],
        },
    ]
    if has_status:
        kpis.append(
            {
                "id": "cancellation_rate",
                "label": "Cancellation rate",
                "unit": "share",
                "numerator": ["cancelled_count"],
                "denominator": ["bookings_count", "cancelled_count"],
                "higher_is_better": False,
            }
        )
    return {
        "kpis": kpis,
        "matrix": {
            "x": "units",
            "y": "average_price",
            "size": "revenue",
            "quadrants": {
                "high_high": "High volume, high price",
                "high_low": "High volume, low price",
                "low_high": "Low volume, high price",
                "low_low": "Low volume, low price",
            },
        },
    }


def _quality(spec: UploadSpec, names: Mapping[str, str]) -> dict[str, Any]:
    has_status = "status" in names
    impact: dict[str, Any] = {
        "measure": "revenue",
        "moves": ["rented_days", "bookings_count", *(["cancelled_count"] if has_status else [])],
    }
    if has_status:
        _, kept = status_words(spec.columns["status"])
        impact["counted"] = {"field": names["status"], "values": kept}
    by_unit = "unit_price" in names and "quantity" in names
    return {
        "amount_field": names.get("amount") or names["unit_price"],
        "quantity_fields": [names["quantity"]] if by_unit else [],
        "impact": impact,
    }


def _whatif(segment: str, baseline_months: int) -> dict[str, Any]:
    def lever(label: str, kind: str) -> dict[str, Any]:
        return {
            "label": label,
            "kind": kind,
            "by": segment,
            "min": -0.3,
            "max": 0.3,
            "step": 0.01,
            "affects": ["revenue"],
        }

    return {
        "baseline_months": baseline_months,
        "elasticity": {
            "quantity": "rented_days",
            "revenue": "revenue",
            "group_by": segment,
            "standard_errors": "serial",
        },
        "levers": {
            "price": lever("Price Δ", "price"),
            "demand": lever("Demand Shift Δ", "demand"),
        },
        "notice": WHATIF_NOTICE,
    }


def build_profile(spec: UploadSpec, registry: Registry) -> Profile:
    """The profile of an upload, with What-If still off (see :func:`with_whatif`).

    Raises:
        ValueError: if the choices do not make a valid profile.
    """
    names = _column_names(spec.columns)
    ids = _segment_ids(names, registry)
    has_status = "status" in names
    label, symbol = spec.currency, CURRENCIES[spec.currency][1]
    return Profile.model_validate(
        {
            "id": spec.workspace_id,
            "label": spec.name,
            "data_label": DATA_LABEL,
            "currency": {"code": label, "symbol": symbol},
            "labels": _labels("quantity" in names, "amount" in names),
            "notes": {"whatif": WHATIF_PENDING, "scd2_audit": SCD2_NOTE},
            "ingest": _ingest(spec, names, ids),
            "quality": _quality(spec, names),
            "source": {
                "monthly": {"table": "gold_kpi_agg", "time_column": "period"},
                "daily": {"table": "gold_kpi_daily", "time_column": "date"},
                "measures": {
                    "rented_days": "units_sold",
                    "revenue": "revenue",
                    "bookings_count": "bookings_count",
                    "cancelled_count": "cancelled_count",
                },
            },
            "dimensions": {ids[t]: {"column": ids[t], "label": spec.columns[t]} for t in ids},
            "segment_by": [*ids.values()],
            "default_metric": "revenue",
            "metrics": {"revenue": {"factors": ["volume", "demand_mix", "price"]}},
            "capabilities": {"scd2_audit": False, "whatif": False, "capacity_cap": False},
            "whatif": _whatif(ids["segment_1"], MAX_BASELINE_MONTHS),
            "overview": _overview(has_status),
        }
    )


def with_whatif(profile: Profile, *, months: int, reason: str | None) -> Profile:
    """The profile with What-If on, or off with ``reason`` in words for the page.

    The baseline is a year, or every complete month when there are fewer.
    """
    data = profile.model_dump(mode="json")
    on = reason is None
    data["capabilities"]["whatif"] = on
    data["notes"]["whatif"] = reason
    data["whatif"]["baseline_months"] = max(1, min(MAX_BASELINE_MONTHS, months))
    return Profile.model_validate(data)


def to_yaml(profile: Profile) -> str:
    """The profile as the text of its file (settings at their default are left out)."""
    data = profile.model_dump(mode="json", exclude_defaults=True)
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)
