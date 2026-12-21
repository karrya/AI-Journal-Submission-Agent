"""Worker-local live browser retention with encrypted handoff recovery."""

from __future__ import annotations

import threading
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar, cast
from uuid import uuid4

from app.automation.handoff import HandoffReason, HandoffRequest, LocalHandoffCoordinator
from app.automation.registration_observation import sanitize_url
from app.core.errors import AppError


@dataclass
class _LiveEntry:
    adapter: Any
    task_id: str
    worker_id: str | None
    thread_id: int
    expires_at: datetime


class SubmissionHandoffManager:
    _managers: ClassVar[weakref.WeakSet[Any]] = weakref.WeakSet()

    def __init__(
        self,
        *,
        root: str | Path | None = None,
        coordinator: LocalHandoffCoordinator | None = None,
        ttl_seconds: int = 1800,
    ):
        self.coordinator = coordinator or LocalHandoffCoordinator(root=root)
        self.ttl_seconds = ttl_seconds
        self._now = getattr(self.coordinator, "_now", None) or (
            lambda: datetime.now(UTC)
        )
        self._live: dict[str, _LiveEntry] = {}
        self._expired: set[str] = set()
        self._lock = threading.Lock()
        self._managers.add(self)

    def _close_entry(self, entry: _LiveEntry) -> None:
        # Synchronous Playwright objects must never be closed from another thread.
        if entry.thread_id != threading.get_ident():
            return
        entry.adapter.reattach()
        entry.adapter.close()

    def sweep(self) -> None:
        now = self._now()
        with self._lock:
            expired = [
                (handoff_id, entry)
                for handoff_id, entry in self._live.items()
                if entry.expires_at <= now
            ]
            for handoff_id, _entry in expired:
                self._live.pop(handoff_id, None)
                self._expired.add(handoff_id)
        for handoff_id, entry in expired:
            try:
                self.coordinator.take_session(handoff_id)
            except Exception:
                pass
            self._close_entry(entry)

    @property
    def live_count(self) -> int:
        self.sweep()
        with self._lock:
            return len(self._live)

    def open(
        self,
        task_id: str,
        adapter,
        reason: str,
        portal_url: str,
        *,
        allowed_hosts=(),
    ) -> str:
        self.sweep()
        handoff_id = str(uuid4())
        expires_at = self._now() + timedelta(seconds=self.ttl_seconds)
        request = HandoffRequest(
            id=handoff_id,
            task_id=str(task_id),
            reason=cast(HandoffReason, reason.casefold()),
            expires_at=expires_at,
            portal_url=sanitize_url(portal_url),
            allowed_hosts=tuple(allowed_hosts or adapter.allowed_hosts),
        )
        self.coordinator.open(request, browser=adapter.browser)
        adapter.detach(handoff_id)
        entry = _LiveEntry(
            adapter=adapter,
            task_id=str(task_id),
            worker_id=getattr(adapter, "worker_id", None),
            thread_id=threading.get_ident(),
            expires_at=expires_at,
        )
        with self._lock:
            self._live[handoff_id] = entry
        return handoff_id

    def take(self, handoff_id: str, *, worker_id: str | None = None):
        self.sweep()
        if handoff_id in self._expired:
            raise AppError(409, "HANDOFF_EXPIRED", "本地人工接管已过期")
        with self._lock:
            entry = self._live.get(handoff_id)
        if entry is not None:
            same_executor = (
                entry.worker_id == worker_id
                and entry.thread_id == threading.get_ident()
            )
            state = self.coordinator.take_session(handoff_id)
            with self._lock:
                self._live.pop(handoff_id, None)
            if same_executor:
                entry.adapter.resume_session_state = None
                entry.adapter.reattach()
                return entry.adapter, None
            return None, state
        state = self.coordinator.take_session(handoff_id)
        return None, state

    def cancel(self, handoff_id: str) -> None:
        with self._lock:
            entry = self._live.pop(handoff_id, None)
        try:
            self.coordinator.take_session(handoff_id)
        except Exception:
            pass
        if entry is not None:
            self._close_entry(entry)

    @classmethod
    def cancel_task(cls, task_id: str) -> None:
        for manager in list(cls._managers):
            with manager._lock:
                ids = [
                    handoff_id
                    for handoff_id, entry in manager._live.items()
                    if entry.task_id == str(task_id)
                ]
            for handoff_id in ids:
                manager.cancel(handoff_id)
