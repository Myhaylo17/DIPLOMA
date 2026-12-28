"""The generated profile: names that reach SQL, data instead of templates, every mapping."""

from __future__ import annotations

import itertools

import pytest
import yaml

from _support import REGISTRY
from kpitree.contracts.ingest import INTERNAL_NAMES
from kpitree.contracts.upload import CURRENCIES
from kpitree.metrics.models import Catalog, Profile, load_registry
from kpitree.metrics.upload_profile import UploadSpec, build_profile, to_yaml, with_whatif

REG = load_registry(REGISTRY)
WS = "ws_0123456789ab"


def _spec(columns: dict[str, str], name: str = "Shop") -> UploadSpec:
    return UploadSpec(WS, name, columns, "ymd", ",", ".", "UAH")


@pytest.mark.parametrize(
    "optional", list(itertools.product((0, 1), repeat=3)), ids=lambda x: "".join(map(str, x))
)
@pytest.mark.parametrize("value", ["amount", "unit_price"])
def test_every_mapping_gives_a_valid_profile(value: str, optional: tuple[int, ...]) -> None:
    columns = {"date": "Day", "segment_1": "Product", value: "Money"}
    extra = {"segment_2": "Region", "quantity": "Qty", "status": "State"}
    columns |= {k: v for (k, v), on in zip(extra.items(), optional, strict=True) if on}
    profile = build_profile(_spec(columns), REG)
    Catalog(REG, profile)  # the cross-checks between profile and registry
    kpis = [k.id for k in profile.overview.kpis] if profile.overview else []
    assert ("cancellation_rate" in kpis) == bool(optional[2])
    assert Profile.model_validate(yaml.safe_load(to_yaml(profile))) == profile


@pytest.mark.parametrize(
    "headers",
    [
        ("month", "Month", "MONTH"),
        ("revenue", "units", "date"),
        ("Товар", "Регіон", "Дата"),
        ("select", "from", "where"),
        ("a b", "a-b", "a_b"),
        ("rented_days", "bookings_count", "event_date"),
        ("1", "2", "3"),
        ("x" * 120, "x" * 119 + "y", "x" * 118),
        ("_", "__", "€"),
    ],
)
def test_names_for_sql_are_distinct_and_clash_with_nothing(headers: tuple[str, str, str]) -> None:
    columns = dict(zip(("segment_1", "segment_2", "date"), headers, strict=True))
    profile = build_profile(_spec({**columns, "amount": "Total"}), REG)
    assert profile.ingest is not None
    names = list(profile.ingest.column_mapping)
    assert len(set(names)) == 4 and not set(names) & INTERNAL_NAMES
    assert set(profile.ingest.column_mapping.values()) == {*headers, "Total"}
    ids = list(profile.dimensions)
    assert len(ids) == 2 and not set(ids) & (set(REG.measures) | {"month", "bucket"})
    assert [profile.dimensions[i].label for i in ids] == list(headers[:2])
    assert all(n.isascii() and n.replace("_", "").isalnum() for n in [*names, *ids])


@pytest.mark.parametrize(
    "name",
    ["x: {y: [1]}", "- a\nb: c", "!!python/object:os.system", "'\"`", "#", "Крамниця № 1", "null"],
)
def test_a_name_is_data_and_never_yaml(name: str) -> None:
    columns = {"date": "when", "segment_1": name, "amount": "a"}
    profile = build_profile(_spec(columns, name), REG)
    loaded = Profile.model_validate(yaml.safe_load(to_yaml(profile)))
    assert loaded == profile and loaded.label == name


def test_the_simulator_is_switched_with_the_reason() -> None:
    columns = {"date": "d", "segment_1": "s", "amount": "a"}
    profile = build_profile(_spec(columns), REG)
    assert profile.capabilities.whatif is False
    on = with_whatif(profile, months=30, reason=None)
    assert on.capabilities.whatif and on.whatif is not None
    assert (on.whatif.baseline_months, on.notes.whatif) == (12, None)
    off = with_whatif(profile, months=5, reason="Because.")
    assert off.whatif is not None and off.whatif.baseline_months == 5
    assert (off.capabilities.whatif, off.notes.whatif) == (False, "Because.")


def test_the_usual_currencies_are_offered() -> None:
    assert {"UAH", "USD", "EUR", "GBP", "PLN"} <= set(CURRENCIES)
