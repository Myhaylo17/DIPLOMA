"""Uploaded workspaces as profiles: catalogs, the list and deletion (ADR-0026).

A workspace is a directory below ``data/workspaces`` plus a row in the state file. Only a row that
says ``ready`` makes it visible. Paths are built from ids the server made; nothing a user typed
names a file.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

import duckdb

from kpitree.api.workspace_store import StoredWorkspace, WorkspaceStore
from kpitree.common import db
from kpitree.common.errors import ConfigError
from kpitree.common.settings import Settings, is_workspace_id
from kpitree.metrics.models import Catalog

log = logging.getLogger("kpitree.api")
INTERRUPTED = "The server was stopped before the file was loaded. Start it again."
_ATTEMPTS = 20  # Windows cannot delete a file that a request still reads
_PAUSE = 0.1
_CATALOGS_KEPT = 100


def remove_tree(path: Path, parent: Path, attempts: int = _ATTEMPTS) -> bool:
    """Delete the directory ``path``, a direct child of ``parent``; ``True`` when it is gone.

    A link or a junction is refused: its target is not ours. Files that are still open are tried
    again for a short time.
    """
    for attempt in range(attempts):
        if path.is_symlink() or path.is_junction():
            log.error("refused to delete a link", extra={"directory": path.name})
            return False
        if not path.exists():
            return True
        if path.resolve().parent != parent.resolve():
            log.error("refused to delete a directory", extra={"directory": path.name})
            return False
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return True
        if attempt < attempts - 1:
            time.sleep(_PAUSE)
    return False


class WorkspaceManager:
    """The workspaces of one API process.

    Args:
        settings: Settings.
        on_forget: Called with the id of a deleted workspace, to drop what is cached about it.
    """

    def __init__(self, settings: Settings, on_forget: Callable[[str], None]) -> None:
        self.settings = settings
        self.store = WorkspaceStore(settings.app_state_db)
        self._on_forget = on_forget
        self._lock = threading.Lock()
        self._catalogs: OrderedDict[str, tuple[int, Catalog]] = OrderedDict()
        self._run_ids: dict[Path, tuple[tuple[int, int], str | None]] = {}

    def catalog(self, workspace_id: str, owner_id: str | None) -> Catalog | None:
        """Catalog of a ready workspace of ``owner_id``; ``None`` if it is unknown, unfinished,
        deleted, broken or somebody else's. A guest (``None``) has no workspaces."""
        if not is_workspace_id(workspace_id):
            return None
        row = self.store.workspace(workspace_id)
        if row is None or row.status != "ready":
            return None
        if owner_id is None or row.owner_id != owner_id:
            return None
        path = self.settings.profile_path(workspace_id)
        try:
            version = path.stat().st_mtime_ns
            with self._lock:
                held = self._catalogs.get(workspace_id)
                if held is not None and held[0] == version:
                    self._catalogs.move_to_end(workspace_id)
                    return held[1]
            catalog = Catalog.load(self.settings.registry_path, path)
        except (OSError, ConfigError):
            log.exception("the profile of a workspace cannot be read", extra={"id": workspace_id})
            return None
        with self._lock:
            self._catalogs[workspace_id] = (version, catalog)
            while len(self._catalogs) > _CATALOGS_KEPT:
                self._catalogs.popitem(last=False)
        return catalog

    def ready(self, owner_id: str | None) -> list[StoredWorkspace]:
        """Workspaces of ``owner_id`` that can be shown, newest first; none for a guest."""
        if owner_id is None:
            return []
        found = self.store.workspaces()
        return [w for w in found if w.status == "ready" and w.owner_id == owner_id]

    def run_id(self, path: Path) -> str | None:
        """Run id of a published database; ``None`` if there is none or it cannot be read."""
        try:
            stat = path.stat()
        except OSError:
            return None
        version = (stat.st_mtime_ns, stat.st_size)
        held = self._run_ids.get(path)
        if held is not None and held[0] == version:
            return held[1]
        try:
            con = db.connect(path, read_only=True, settings=self.settings)
            try:
                value = db.scalar(con, "SELECT value FROM etl_meta WHERE key = 'run_id'")
            finally:
                con.close()
        except (duckdb.Error, OSError):
            return None
        found = None if value is None else str(value)
        self._run_ids[path] = (version, found)
        return found

    def delete(self, workspace_id: str, owner_id: str) -> bool:
        """Delete a ready workspace; ``False`` if the owner has none with this id.

        It is hidden first, so no new request opens its files. What cannot be deleted now stays
        behind a hidden row and is tried again when the list is read and at the next start.
        """
        if not is_workspace_id(workspace_id):
            return False
        if not self.store.mark_deleting(workspace_id, owner_id):
            return False
        self.store.remove_traces(workspace_id)
        with self._lock:
            self._catalogs.pop(workspace_id, None)
        self._on_forget(workspace_id)
        self.discard(workspace_id)
        return True

    def discard(self, workspace_id: str, attempts: int = _ATTEMPTS) -> None:
        """Remove the files of a hidden workspace, then its row."""
        path = self.settings.workspace_dir(workspace_id)
        if remove_tree(path, self.settings.workspaces_dir, attempts):
            self.store.forget(workspace_id)
        else:
            log.warning("files of a workspace are still in use", extra={"id": workspace_id})

    def sweep(self) -> None:
        """Try again to remove what earlier deletions left."""
        for w in self.store.workspaces():
            if w.status == "deleting":
                self.discard(w.workspace_id, attempts=1)

    def recover(self) -> None:
        """At start: jobs that a stopped process left behind have failed; their files go."""
        self.store.migrate()
        if ownerless := [w.workspace_id for w in self.store.workspaces() if w.owner_id is None]:
            log.warning("workspaces without an owner, nobody can open them: %s", ownerless)
        for job in self.store.unfinished_jobs():
            self.store.fail(job.job_id, job.workspace_id, "interrupted", INTERRUPTED)
            self.store.remove_traces(job.workspace_id)
        self.sweep()
