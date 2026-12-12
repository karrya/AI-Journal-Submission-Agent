"""Worker-local, expiring browser handoffs with no persisted browser secrets."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from app.automation.browser import AutomationBrowser
from app.automation.network_policy import BrowserNetworkPolicy
from app.core.config import get_settings
from app.core.errors import AppError


HandoffReason = Literal["captcha", "mfa", "email_verification"]


@dataclass(frozen=True)
class HandoffRequest:
    id: str
    task_id: str
    reason: HandoffReason
    expires_at: datetime
    portal_url: str | None = None
    allowed_hosts: tuple[str, ...] = ()


class HandoffCoordinator(Protocol):
    def open(self, request: HandoffRequest) -> None: ...

    def complete(self, handoff_id: str) -> None: ...


class LocalHandoffCoordinator:
    """Keep only non-secret handoff metadata on the Worker host."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        open_browser: Callable[[HandoffRequest], object] | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self.root = Path(root or Path(get_settings().storage_root) / "handoffs")
        self._open_browser = open_browser or self._launch_browser
        self._now = now or (lambda: datetime.now(UTC))
        self._browsers: dict[str, AutomationBrowser] = {}

    @staticmethod
    def _uuid(value: str) -> str:
        parsed = str(UUID(value))
        if parsed != value.lower():
            raise ValueError("handoff and task IDs must be canonical UUIDs")
        return parsed

    def _path(self, handoff_id: str) -> Path:
        return self.root / f"{self._uuid(handoff_id)}.json"

    @staticmethod
    def _launch_browser(request: HandoffRequest) -> AutomationBrowser:
        if request.portal_url is None or not request.allowed_hosts:
            raise RuntimeError("a controlled portal URL is required for local handoff")
        policy = BrowserNetworkPolicy(
            allowed_hosts=request.allowed_hosts,
            allow_loopback=os.environ.get("ENVIRONMENT") == "test",
            environment=os.environ.get("ENVIRONMENT", "development"),
        )
        browser = AutomationBrowser(policy, headless=False)
        entered = browser.__enter__()
        try:
            entered.goto(request.portal_url)
        except Exception:
            entered.__exit__(None, None, None)
            raise
        # Keep the controlled browser open until the Worker-local user finishes.
        return entered

    def open(self, request: HandoffRequest) -> None:
        handoff_id = self._uuid(request.id)
        task_id = self._uuid(request.task_id)
        if request.reason not in {"captcha", "mfa", "email_verification"}:
            raise ValueError("unsupported handoff reason")
        expires_at = request.expires_at
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("handoff expiry must include a timezone")
        state = {
            "id": handoff_id,
            "task_id": task_id,
            "reason": request.reason,
            "expires_at": expires_at.astimezone(UTC).isoformat(),
            "portal_url": request.portal_url,
            "allowed_hosts": list(request.allowed_hosts),
        }
        path = self._path(handoff_id)
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(self.root, 0o700)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                descriptor = -1
                json.dump(state, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            opened = self._open_browser(request)
            if isinstance(opened, AutomationBrowser):
                self._browsers[handoff_id] = opened
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def complete(self, handoff_id: str) -> None:
        path = self._path(handoff_id)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise AppError(409, "HANDOFF_INVALID", "本地人工接管状态不存在或无效") from None
        try:
            expires_at = datetime.fromisoformat(state["expires_at"])
        except (KeyError, TypeError, ValueError):
            raise AppError(409, "HANDOFF_INVALID", "本地人工接管状态不存在或无效") from None
        if expires_at <= self._now():
            raise AppError(409, "HANDOFF_EXPIRED", "本地人工接管已过期，请重新执行任务")
        browser = self._browsers.pop(handoff_id, None)
        if browser is not None:
            browser.__exit__(None, None, None)
        path.unlink(missing_ok=True)
