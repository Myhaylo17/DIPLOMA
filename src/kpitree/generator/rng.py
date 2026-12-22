"""Named random streams derived from one seed (ADR-0006).

Each concern owns a stream built as ``Generator(PCG64(SeedSequence(seed, spawn_key=(id,))))``.
Stream ids are fixed forever: adding a feature adds a new id and never shifts another stream.
"""

from __future__ import annotations

from typing import Final

import numpy as np

STREAM_IDS: Final[dict[str, int]] = {
    "demand": 1,
    "duration": 2,
    "lead": 3,
    "cancel": 4,
    "price": 5,
    "vehicle_choice": 6,
    "maintenance": 7,
    "fleet_events": 8,
    "tariffs": 9,
    "defects": 10,
}


def make_stream(seed: int, name: str) -> np.random.Generator:
    """Return the generator of stream ``name`` for ``seed``.

    Raises:
        KeyError: ``name`` is not a registered stream.
    """
    stream_id = STREAM_IDS[name]
    return np.random.Generator(
        np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(stream_id,)))
    )


def make_streams(seed: int) -> dict[str, np.random.Generator]:
    """Return all named streams for ``seed``."""
    return {name: make_stream(seed, name) for name in STREAM_IDS}
