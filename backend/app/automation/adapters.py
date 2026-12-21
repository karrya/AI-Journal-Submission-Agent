"""Adapter-facing immutable DTOs and controlled execution failures."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol


class AdapterExecutionError(Exception):
    """An adapter failure with an explicit pre-marker retry decision."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool,
        code: str = "ADAPTER_EXECUTION_ERROR",
    ):
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class AdapterContractError(AdapterExecutionError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message, retryable=retryable, code="ADAPTER_CONTRACT_ERROR")


class AdapterAuthenticationError(AdapterExecutionError):
    def __init__(self, message: str, *, code: str = "ACCOUNT_LOGIN_FAILED"):
        super().__init__(message, retryable=False, code=code)


@dataclass(frozen=True)
class EvidenceInput:
    kind: str
    content_type: str
    content: bytes


@dataclass(frozen=True)
class FrozenUpload:
    path: Path
    purpose: str
    filename: str
    sha256: str
    file_id: str | None = None


@dataclass(frozen=True)
class AdapterContext:
    portal_url: str
    allowed_hosts: tuple[str, ...]
    login_name: str
    secret: str
    metadata: dict[str, Any]
    authors: tuple[dict[str, Any], ...]
    declarations: dict[str, bool]
    files: tuple[FrozenUpload, ...]
    checkpoint: dict[str, Any]
    journal_id: str | None = None
    journal_name: str | None = None
    portal_id: str | None = None
    manuscript_version_id: str | None = None
    session_state: dict[str, Any] | None = None
    task_id: str | None = None
    checkpoint_callback: Callable[[dict], None] | None = None
    final_submission_authorized: bool = False
    final_action_callback: Callable[[], None] | None = None


@dataclass(frozen=True)
class PreparationResult:
    summary: dict[str, Any]
    checkpoint: dict[str, Any]
    evidence: tuple[EvidenceInput, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SubmissionReceipt:
    external_manuscript_id: str
    external_status: str | None = None
    evidence: tuple[EvidenceInput, ...] = field(default_factory=tuple)


class SubmissionAdapter(Protocol):
    def prepare(self, context: AdapterContext) -> PreparationResult: ...

    def submit(
        self, context: AdapterContext, expected_summary: dict[str, Any]
    ) -> SubmissionReceipt: ...
