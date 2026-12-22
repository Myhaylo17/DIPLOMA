"""``docs/openapi.json``: the committed snapshot of the API contract (ADR-0005).

``python -m kpitree.api.openapi`` rewrites it (``make openapi``); ``tests/api/test_openapi.py``
fails when the application and the file differ. The frontend types are generated from this file.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI

from kpitree.api.app import create_app

SNAPSHOT = Path("docs/openapi.json")


def render(app: FastAPI) -> str:
    """Canonical text of the application's OpenAPI document (sorted keys, LF, final newline)."""
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    """Write the snapshot."""
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    with SNAPSHOT.open("w", encoding="utf-8", newline="\n") as f:
        f.write(render(create_app()))
    print(f"wrote {SNAPSHOT}")  # noqa: T201


if __name__ == "__main__":
    main()
