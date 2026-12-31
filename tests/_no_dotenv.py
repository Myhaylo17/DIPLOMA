"""Imported first by ``conftest.py``: no test may read the ``.env`` of the developer, which could
change a result or send real mail."""

import os

os.environ["KPITREE_ENV_FILE"] = ""
