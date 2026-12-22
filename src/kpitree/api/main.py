"""ASGI entry point: ``uvicorn kpitree.api.main:app``."""

from __future__ import annotations

import uvicorn

from kpitree.api.app import create_app
from kpitree.common.settings import Settings

app = create_app()


def main() -> None:
    """Serve on the configured localhost port (``make run``)."""
    cfg = Settings()
    uvicorn.run("kpitree.api.main:app", host=cfg.api_host, port=cfg.api_port)


if __name__ == "__main__":
    main()
