"""Display names in the shipped profile against the generator that names the branches (audit M6)."""

from __future__ import annotations

import pytest

from kpitree.generator.config import load_config
from kpitree.generator.world import build_branches
from kpitree.metrics.models import Catalog


@pytest.mark.parametrize("tier", ["T", "S", "M", "L"])
def test_every_named_branch_carries_its_city(catalog: Catalog, tier: str) -> None:
    labels = catalog.profile.dimensions["branch"].value_labels
    cities = {b.branch_id: b.city for b in build_branches(load_config(tier))}  # type: ignore[arg-type]
    shared = labels.keys() & cities.keys()
    assert shared, "no branch of this tier has a name"
    assert {b: labels[b] for b in shared} == {b: cities[b] for b in shared}
