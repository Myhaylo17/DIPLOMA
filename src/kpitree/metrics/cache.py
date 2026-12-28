"""Bounded, thread-safe cache of results that depend only on the published data (ADR-0024).

A published database never changes in place: the ETL replaces the file and the content gets another
``data_version``. A result computed from the data alone, without request values in it, can
therefore be kept until that version changes.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field

_Key = tuple[str, str, Hashable]


@dataclass
class _Pending:
    """A computation in progress: its lock and the number of callers that hold or await it."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    callers: int = 0


class VersionedCache[T]:
    """Results per ``(profile, data version, key)``, at most ``capacity`` of them.

    * The least recently used entry leaves first. Storing a result of a new data version drops the
      entries of the profile's other versions at once.
    * One key is computed once: callers that ask for it meanwhile wait for the result. Callers of
      other keys do not wait, neither for each other nor for a stored entry.
    * An exception is not stored. It reaches the caller whose computation failed, and the next one
      waiting computes again on its own connection.

    Every caller gets the same object, so a stored value must not be changed.
    """

    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("a cache needs room for at least one entry")
        self.capacity = capacity
        self._lock = threading.Lock()  # guards both dictionaries, never held while computing
        self._entries: OrderedDict[_Key, T] = OrderedDict()
        self._pending: dict[_Key, _Pending] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get(self, profile: str, data_version: str, key: Hashable, compute: Callable[[], T]) -> T:
        """The stored result, or the one of ``compute()``, which is then stored."""
        full: _Key = (profile, data_version, key)
        with self._lock:
            if full in self._entries:
                return self._touch(full)
            pending = self._pending.setdefault(full, _Pending())
            pending.callers += 1
        try:
            with pending.lock:
                with self._lock:
                    if full in self._entries:  # another caller finished while this one waited
                        return self._touch(full)
                value = compute()
                with self._lock:
                    self._store(full, value)
                return value
        finally:
            with self._lock:
                pending.callers -= 1
                if pending.callers == 0:
                    del self._pending[full]

    def drop(self, profile: str) -> None:
        """Remove every entry of a profile (its data are deleted)."""
        with self._lock:
            for old in [k for k in self._entries if k[0] == profile]:
                del self._entries[old]

    def _touch(self, full: _Key) -> T:
        self._entries.move_to_end(full)
        return self._entries[full]

    def _store(self, full: _Key, value: T) -> None:
        profile, version, _ = full
        for old in [k for k in self._entries if k[0] == profile and k[1] != version]:
            del self._entries[old]
        self._entries[full] = value
        while len(self._entries) > self.capacity:
            self._entries.popitem(last=False)
