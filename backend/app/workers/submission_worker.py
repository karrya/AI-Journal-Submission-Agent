"""Lease-safe submission execution with a committed final-action marker."""

from __future__ import annotations

import hashlib
import logging
import os
import random
import shutil
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import InvalidToken
from sqlalchemy import and_, or_, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.automation.adapters import (
    AdapterContext,
    AdapterContractError,
    AdapterExecutionError,
    EvidenceInput,
    FrozenUpload,
    PreparationResult,
    SubmissionAdapter,
    SubmissionReceipt,
)
from app.automation.registry import AdapterRegistry
from app.automation.submission_handoff import SubmissionHandoffRequested
from app.core.errors import AppError
from app.models import (
    Journal,
    JournalAccount,
    JournalSubmissionPortal,
    ManuscriptFile,
    RegistrationTask,
    Submission,
    SubmissionConfirmation,
    SubmissionEvidence,
    SubmissionFile,
    SubmissionStatusHistory,
    SubmissionTask,
    User,
    utc_now,
)
from app.services.audit import AuditService
from app.services.credentials import (
    CredentialStore,
    CredentialStoreError,
    EncryptedSessionStore,
    MacOSKeychainCredentialStore,
)
from app.services.storage import StorageService
from app.services.submission_automation import require_submission_automation_enabled
from app.services.submission_evidence import SubmissionEvidenceService
from app.services.submission_preparation import SubmissionPreparationService
from app.services.submission_task_workflow import (
    FINAL_SUBMIT_ACTION,
    FINAL_SUBMIT_STARTED,
    SubmissionTaskWorkflowService,
)

logger = logging.getLogger(__name__)

_AUDIT_FIELDS = frozenset(
    {"task_status", "current_step", "retryable", "retry_count", "error_code"}
)
_CHUNK_SIZE = 1024 * 1024
_AGENT_CHECKPOINT_FIELDS = frozenset(
    {
        "schema_version",
        "phase",
        "action_count",
        "draft_id",
        "draft_url",
        "portal_url",
        "normalized_host",
    }
)


class TaskCancelled(Exception):
    pass


class TaskLeaseLost(Exception):
    pass


@dataclass
class _Execution:
    adapter: SubmissionAdapter
    adapter_code: str
    context: AdapterContext
    confirmation: SubmissionConfirmation | None
    expected_summary: dict[str, Any] | None
    temporary_directory: Path


class SubmissionWorker:
    def __init__(
        self,
        engine: Engine,
        *,
        worker_id: str,
        adapter_registry: Any = None,
        credential_store: CredentialStore | None = None,
        storage: StorageService | None = None,
        lease_seconds: float = 300,
        retry_base_seconds: int = 5,
        max_retry_delay_seconds: int = 300,
        retry_jitter_ratio: float = 0.2,
        max_retries: int = 3,
        handoff_manager=None,
    ):
        if not 0 <= retry_jitter_ratio <= 1:
            raise ValueError("retry_jitter_ratio must be between 0 and 1")
        if max_retries < 0:
            raise ValueError("max_retries must not be negative")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        self.engine = engine
        self.worker_id = worker_id
        self.adapter_registry = adapter_registry
        self.storage = storage or StorageService()
        self.credentials = credential_store or MacOSKeychainCredentialStore(
            storage_root=self.storage.root
        )
        self.lease_seconds = lease_seconds
        self.retry_base_seconds = retry_base_seconds
        self.max_retry_delay_seconds = max_retry_delay_seconds
        self.retry_jitter_ratio = retry_jitter_ratio
        self.max_retries = max_retries
        self.workflow = SubmissionTaskWorkflowService()
        self.handoff_manager = handoff_manager or getattr(
            adapter_registry, "handoff_manager", None
        )

    @staticmethod
    def _audit(
        session: Session,
        task: SubmissionTask,
        *,
        action: str,
        result: str,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        error_code: str | None = None,
    ) -> None:
        submission = session.get(Submission, task.submission_id)
        AuditService(session).record(
            actor_user_id=None,
            actor_type="system",
            category="business",
            action=action,
            target_type="submission_task",
            target_id=task.id,
            author_id=submission.author_id if submission else None,
            request_id=str(uuid4()),
            result=result,
            before=before,
            after=after,
            allowed_fields=_AUDIT_FIELDS,
            error_code=error_code,
            error_message="投稿任务执行失败；详细适配器消息未写入审计"
            if error_code
            else None,
        )

    @staticmethod
    def _claimable(task_id: str, now: datetime):
        return and_(
            SubmissionTask.id == task_id,
            SubmissionTask.cancel_requested.is_(False),
            SubmissionTask.last_external_action.is_(None),
            or_(
                and_(
                    SubmissionTask.task_status == "PENDING",
                    SubmissionTask.available_at <= now,
                ),
                and_(
                    SubmissionTask.task_status == "PROCESSING",
                    SubmissionTask.lease_expires_at.is_not(None),
                    SubmissionTask.lease_expires_at < now,
                ),
            ),
        )

    @staticmethod
    def _lease_valid(task: SubmissionTask, now: datetime) -> bool:
        return task.lease_expires_at is not None and task.lease_expires_at > now

    def _ensure_owned(self, task: SubmissionTask) -> None:
        if task.cancel_requested or task.task_status == "CANCELLED":
            raise TaskCancelled()
        if task.worker_id != self.worker_id or task.task_status != "PROCESSING":
            raise TaskLeaseLost()
        if not self._lease_valid(task, utc_now()):
            raise TaskLeaseLost()

    @staticmethod
    def _lock_submission(session: Session, submission_id: str) -> Submission:
        submission = session.scalar(
            select(Submission).where(Submission.id == submission_id).with_for_update()
        )
        if submission is None:
            raise AdapterContractError("submission for claimed task is missing")
        return submission

    def _set_business_status(
        self,
        session: Session,
        task: SubmissionTask,
        target: str,
        *,
        note: str,
    ) -> Submission:
        submission = self._lock_submission(session, task.submission_id)
        previous = submission.status
        if previous != target:
            submission.status = target
            session.add(
                SubmissionStatusHistory(
                    submission_id=submission.id,
                    from_status=previous,
                    to_status=target,
                    source="automation",
                    task_id=task.id,
                    note=note,
                )
            )
        return submission

    def _apply_unknown(
        self,
        session: Session,
        task: SubmissionTask,
        *,
        code: str,
        now: datetime | None = None,
    ) -> None:
        now = now or utc_now()
        before = {"task_status": task.task_status, "retryable": task.retryable}
        self._set_business_status(
            session,
            task,
            "submission_unknown",
            note="最终外部投稿动作结果不确定，等待人工核查",
        )
        task.task_status = "FAILED"
        task.current_step = "SUBMISSION_UNKNOWN"
        task.retryable = False
        task.available_at = now
        task.worker_id = None
        task.lease_expires_at = None
        task.last_heartbeat_at = now
        task.last_activity_at = now
        task.completed_at = now
        task.error_code = code
        task.error_message = "最终投稿结果未知，必须人工核查"
        self._audit(
            session,
            task,
            action="submission.task.submission_unknown",
            result="failure",
            before=before,
            after={
                "task_status": "FAILED",
                "current_step": "SUBMISSION_UNKNOWN",
                "retryable": False,
                "retry_count": task.retry_count,
                "error_code": code,
            },
            error_code=code,
        )

    def _recover_expired_submissions(self, now: datetime) -> None:
        with Session(bind=self.engine, expire_on_commit=False) as session:
            candidates = session.execute(
                select(SubmissionTask.id, SubmissionTask.submission_id).where(
                    SubmissionTask.task_status == "PROCESSING",
                    SubmissionTask.last_external_action.is_not(None),
                    SubmissionTask.reconciled_at.is_(None),
                    SubmissionTask.lease_expires_at.is_not(None),
                    SubmissionTask.lease_expires_at < now,
                )
            ).all()
            for task_id, submission_id in candidates:
                submission_id = session.scalar(
                    select(Submission.id)
                    .where(Submission.id == submission_id)
                    .with_for_update()
                )
                if submission_id is None:
                    continue
                task = session.scalar(
                    select(SubmissionTask)
                    .where(SubmissionTask.id == task_id)
                    .with_for_update()
                )
                if (
                    task is None
                    or task.task_status != "PROCESSING"
                    or task.last_external_action is None
                    or task.reconciled_at is not None
                    or task.lease_expires_at is None
                    or task.lease_expires_at >= now
                ):
                    continue
                self._apply_unknown(
                    session, task, code="LEASE_EXPIRED_AFTER_EXTERNAL_ACTION", now=now
                )
            session.commit()

    def claim_next(self) -> str | None:
        now = utc_now()
        self._recover_expired_submissions(now)
        with Session(bind=self.engine) as session:
            candidates = session.execute(
                select(SubmissionTask.id, SubmissionTask.journal_account_id)
                .where(
                    SubmissionTask.cancel_requested.is_(False),
                    SubmissionTask.last_external_action.is_(None),
                    or_(
                        and_(
                            SubmissionTask.task_status == "PENDING",
                            SubmissionTask.available_at <= now,
                        ),
                        and_(
                            SubmissionTask.task_status == "PROCESSING",
                            SubmissionTask.lease_expires_at.is_not(None),
                            SubmissionTask.lease_expires_at < now,
                        ),
                    ),
                )
                .order_by(SubmissionTask.created_at, SubmissionTask.id)
            ).all()

        for candidate_id, candidate_account_id in candidates:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                account = session.scalar(
                    select(JournalAccount)
                    .where(JournalAccount.id == candidate_account_id)
                    .with_for_update()
                )
                if account is None:
                    continue
                candidate = session.scalar(
                    select(SubmissionTask)
                    .where(SubmissionTask.id == candidate_id)
                    .with_for_update()
                )
                if (
                    candidate is None
                    or candidate.journal_account_id != candidate_account_id
                ):
                    continue
                competing = session.scalar(
                    select(SubmissionTask.id)
                    .where(
                        SubmissionTask.journal_account_id == candidate.journal_account_id,
                        SubmissionTask.id != candidate.id,
                        SubmissionTask.task_status == "PROCESSING",
                        SubmissionTask.lease_expires_at.is_not(None),
                        SubmissionTask.lease_expires_at >= now,
                    )
                    .limit(1)
                )
                if competing is not None:
                    continue
                before = {
                    "task_status": candidate.task_status,
                    "retry_count": candidate.retry_count,
                }
                claimed = session.execute(
                    update(SubmissionTask)
                    .where(self._claimable(candidate.id, now))
                    .values(
                        task_status="PROCESSING",
                        current_step="CLAIMED",
                        worker_id=self.worker_id,
                        lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                        available_at=now,
                        last_heartbeat_at=now,
                        last_activity_at=now,
                        started_at=now,
                        completed_at=None,
                        retry_count=SubmissionTask.retry_count + 1,
                        retryable=False,
                        error_code=None,
                        error_message=None,
                    )
                    .execution_options(synchronize_session=False)
                )
                if claimed.rowcount != 1:
                    session.rollback()
                    continue
                self._audit(
                    session,
                    candidate,
                    action="submission.task.claim",
                    result="success",
                    before=before,
                    after={
                        "task_status": "PROCESSING",
                        "current_step": "CLAIMED",
                        "retryable": False,
                        "retry_count": candidate.retry_count + 1,
                    },
                )
                session.commit()
                return candidate.id
        return None

    def run_one(self) -> bool:
        task_id = self.claim_next()
        if task_id is None:
            return False
        self.execute_claimed(task_id)
        return True

    run_once = run_one

    def _adapter(
        self, task: SubmissionTask, portal: JournalSubmissionPortal
    ) -> SubmissionAdapter:
        if self.adapter_registry is None:
            raise AdapterExecutionError(
                "no adapter registry configured",
                retryable=False,
                code="ADAPTER_UNSUPPORTED",
            )
        try:
            if (
                task.adapter_code == "UNIVERSAL_AI"
                and task.browser_handoff_id
                and self.handoff_manager is None
            ):
                raise AdapterExecutionError(
                    "submission handoff manager is unavailable",
                    retryable=False,
                    code="HANDOFF_SESSION_EXPIRED",
                )
            if (
                task.adapter_code == "UNIVERSAL_AI"
                and task.browser_handoff_id
                and self.handoff_manager is not None
            ):
                resumed, session_state = self.handoff_manager.take(
                    task.browser_handoff_id, worker_id=self.worker_id
                )
                if resumed is not None:
                    return cast(SubmissionAdapter, resumed)
            registry = self.adapter_registry
            if isinstance(registry, AdapterRegistry):
                registry = registry.for_portal(portal)
            adapter = registry.get(task.adapter_code, task.adapter_version)
            if (
                task.adapter_code == "UNIVERSAL_AI"
                and task.browser_handoff_id
                and self.handoff_manager is not None
                and session_state is not None
            ):
                adapter.resume_session_state = session_state
        except AdapterExecutionError:
            raise
        except (KeyError, LookupError):
            raise AdapterExecutionError(
                "configured adapter is unavailable",
                retryable=False,
                code="ADAPTER_UNSUPPORTED",
            ) from None
        if adapter is None:
            raise AdapterExecutionError(
                "configured adapter is unavailable",
                retryable=False,
                code="ADAPTER_UNSUPPORTED",
            )
        return cast(SubmissionAdapter, adapter)

    @staticmethod
    def _close_adapter(adapter: SubmissionAdapter) -> None:
        if getattr(adapter, "detached", False):
            return
        close = getattr(adapter, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                logger.error("could not close submission adapter browser")

    @staticmethod
    def _file_integrity_error() -> AdapterExecutionError:
        return AdapterExecutionError(
            "frozen file failed integrity verification",
            retryable=False,
            code="FILE_INTEGRITY_ERROR",
        )

    def _persist_adapter_session(self, task_id: str, adapter) -> None:
        if getattr(adapter, "detached", False):
            return
        browser = getattr(adapter, "browser", None)
        read_state = getattr(browser, "storage_state", None)
        if not callable(read_state):
            return
        try:
            state = read_state()
        except Exception:
            return
        if not isinstance(state, dict):
            return
        try:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                task = session.get(SubmissionTask, str(task_id))
                if task is None or task.adapter_code != "UNIVERSAL_AI":
                    return
                account = session.get(JournalAccount, task.journal_account_id)
                if account is None or account.status != "active":
                    return
                expected_reference = getattr(
                    adapter, "session_reference_at_start", account.session_ref
                )
                if account.session_ref != expected_reference:
                    return
                store = EncryptedSessionStore(
                    self.credentials, storage_root=self.storage.root
                )
                new_reference = store.save(account.id, state)
                now = utc_now()
                reference_matches = (
                    JournalAccount.session_ref.is_(None)
                    if expected_reference is None
                    else JournalAccount.session_ref == expected_reference
                )
                result = session.execute(
                    update(JournalAccount)
                    .where(
                        JournalAccount.id == account.id,
                        JournalAccount.status == "active",
                        reference_matches,
                    )
                    .values(session_ref=new_reference, last_login_at=now)
                )
                if result.rowcount != 1:
                    session.rollback()
                    self.credentials.delete(new_reference)
                    return
                account.session_ref = new_reference
                session.commit()
                if expected_reference and expected_reference != new_reference:
                    self.credentials.delete(expected_reference)
        except Exception:
            logger.warning("could not persist universal submission session", exc_info=True)

    def _copy_verified_upload(self, record: ManuscriptFile, snapshot: SubmissionFile, target: Path) -> FrozenUpload:
        if (
            record.manuscript_version_id != snapshot.manuscript_version_id
            or record.size_bytes != snapshot.size_bytes
            or record.sha256 != snapshot.sha256
            or record.deleted_at is not None
            or record.status != "active"
        ):
            raise self._file_integrity_error()
        try:
            integrity, descriptor = self.storage.open_verified(
                record.storage_path, snapshot.size_bytes, snapshot.sha256
            )
        except (OSError, ValueError):
            raise self._file_integrity_error() from None
        if integrity != "normal" or descriptor is None:
            raise self._file_integrity_error()

        digest = hashlib.sha256()
        size = 0
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        try:
            with os.fdopen(descriptor, "rb", closefd=True) as source:
                output_descriptor = os.open(target, flags, 0o600)
                with os.fdopen(output_descriptor, "wb", closefd=True) as destination:
                    while chunk := source.read(_CHUNK_SIZE):
                        destination.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    destination.flush()
                    os.fsync(destination.fileno())
        except OSError:
            raise self._file_integrity_error() from None
        if size != snapshot.size_bytes or digest.hexdigest() != snapshot.sha256:
            raise self._file_integrity_error()
        return FrozenUpload(
            path=target,
            purpose=snapshot.purpose,
            filename=snapshot.original_filename,
            sha256=snapshot.sha256,
            file_id=snapshot.id,
        )

    def save_agent_checkpoint(self, task_id: str, checkpoint: dict) -> None:
        values = {
            key: deepcopy(value)
            for key, value in checkpoint.items()
            if key in _AGENT_CHECKPOINT_FIELDS
        }
        if "action_count" in values and (
            not isinstance(values["action_count"], int)
            or isinstance(values["action_count"], bool)
            or values["action_count"] < 0
        ):
            raise AdapterExecutionError(
                "invalid AI checkpoint", retryable=False, code="AI_CHECKPOINT_INVALID"
            )
        with Session(bind=self.engine, expire_on_commit=False) as session:
            task = session.get(SubmissionTask, str(task_id))
            now = utc_now()
            if task is None or task.worker_id != self.worker_id:
                raise TaskLeaseLost()
            if task.cancel_requested:
                raise TaskCancelled()
            if (
                task.task_status != "PROCESSING"
                or task.last_external_action is not None
                or task.lease_expires_at is None
                or task.lease_expires_at <= now
            ):
                raise TaskLeaseLost()
            merged = {**deepcopy(task.checkpoint), **values}
            result = session.execute(
                update(SubmissionTask)
                .where(
                    SubmissionTask.id == task.id,
                    SubmissionTask.worker_id == self.worker_id,
                    SubmissionTask.task_status == "PROCESSING",
                    SubmissionTask.cancel_requested.is_(False),
                    SubmissionTask.last_external_action.is_(None),
                    SubmissionTask.lease_expires_at > now,
                )
                .values(
                    checkpoint=merged,
                    lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                    last_heartbeat_at=now,
                    last_activity_at=now,
                )
            )
            if result.rowcount != 1:
                session.rollback()
                raise TaskLeaseLost()
            session.commit()

    @staticmethod
    def _universal_portal_current(
        task: SubmissionTask, portal: JournalSubmissionPortal
    ) -> bool:
        host = (urlsplit(portal.final_url).hostname or "").lower().rstrip(".")
        allowed = {
            str(item).lower().rstrip(".")
            for item in (portal.adapter_allowed_domains or [])
        }
        return (
            portal.support_status in {"SUPPORTED", "TESTING"}
            and portal.verification_status == "VERIFIED"
            and portal.access_status == "ACCESSIBLE"
            and not portal.disabled_reason
            and bool(host)
            and host == (portal.normalized_host or "").lower().rstrip(".")
            and task.checkpoint.get("portal_url") == portal.final_url
            and task.checkpoint.get("normalized_host") == portal.normalized_host
            and (not allowed or host in allowed)
        )

    def _build_execution(self, task_id: str) -> _Execution:
        temporary_directory: Path | None = None
        adapter: SubmissionAdapter | None = None
        try:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                task = session.get(SubmissionTask, task_id)
                if task is None:
                    raise TaskLeaseLost()
                self._ensure_owned(task)
                if task.last_external_action is not None:
                    raise TaskLeaseLost()
                account = session.get(JournalAccount, task.journal_account_id)
                portal = session.get(JournalSubmissionPortal, task.portal_id)
                submission = session.get(Submission, task.submission_id)
                journal = (
                    session.get(Journal, submission.journal_id)
                    if submission is not None
                    else None
                )
                if (
                    account is None
                    or portal is None
                    or submission is None
                    or journal is None
                    or submission.status not in {"preparing", "awaiting_confirmation"}
                    or account.status != "active"
                    or account.portal_id != task.portal_id
                    or account.author_id != submission.author_id
                    or (
                        task.adapter_code != "UNIVERSAL_AI"
                        and portal.adapter_version != task.adapter_version
                    )
                    or (
                        task.adapter_code != "UNIVERSAL_AI"
                        and portal.adapter_code != task.adapter_code
                    )
                    or (
                        task.adapter_code == "UNIVERSAL_AI"
                        and not self._universal_portal_current(task, portal)
                    )
                ):
                    raise AdapterExecutionError(
                        "frozen account or portal is no longer usable",
                        retryable=False,
                        code="SUBMISSION_PREREQUISITE_INVALID",
                    )
                try:
                    secret = self.credentials.get(account.credential_ref)
                except CredentialStoreError:
                    raise AdapterExecutionError(
                        "secure credential is unavailable",
                        retryable=False,
                        code="CREDENTIAL_UNAVAILABLE",
                    ) from None
                session_state = None
                if account.session_ref is not None:
                    try:
                        session_state = EncryptedSessionStore(
                            self.credentials, storage_root=self.storage.root
                        ).open(account.id, account.session_ref)
                    except (
                        CredentialStoreError,
                        InvalidToken,
                        OSError,
                        ValueError,
                        TypeError,
                    ):
                        session_state = None
                if secret is None and session_state is None:
                    raise AdapterExecutionError(
                        "secure credential and session are unavailable",
                        retryable=False,
                        code="CREDENTIAL_UNAVAILABLE",
                    )

                confirmation = session.scalar(
                    select(SubmissionConfirmation)
                    .where(
                        SubmissionConfirmation.submission_task_id == task.id,
                        SubmissionConfirmation.action_type == FINAL_SUBMIT_ACTION,
                        SubmissionConfirmation.consumed_at.is_not(None),
                    )
                    .order_by(SubmissionConfirmation.created_at.desc())
                    .limit(1)
                )
                expected_summary = deepcopy(task.confirmation_summary)
                if confirmation is not None:
                    self.workflow.validate_final_confirmation(task, confirmation)

                temporary_directory = Path(
                    tempfile.mkdtemp(prefix="submission-", dir=self.storage.temp_root)
                )
                os.chmod(temporary_directory, 0o700)
                snapshots = list(
                    session.scalars(
                        select(SubmissionFile)
                        .where(SubmissionFile.submission_task_id == task.id)
                        .order_by(SubmissionFile.purpose, SubmissionFile.id)
                    )
                )
                uploads = []
                for index, snapshot in enumerate(snapshots):
                    record = session.get(ManuscriptFile, snapshot.manuscript_file_id)
                    if record is None:
                        raise self._file_integrity_error()
                    filename = snapshot.original_filename
                    if (
                        not filename
                        or filename in {".", ".."}
                        or Path(filename).name != filename
                        or "/" in filename
                        or "\\" in filename
                        or "\x00" in filename
                    ):
                        raise self._file_integrity_error()
                    upload_directory = temporary_directory / f"{index:03d}"
                    upload_directory.mkdir(mode=0o700)
                    uploads.append(
                        self._copy_verified_upload(
                            record,
                            snapshot,
                            upload_directory / filename,
                        )
                    )
                if not uploads:
                    raise self._file_integrity_error()
                context = AdapterContext(
                    portal_url=portal.final_url,
                    allowed_hosts=tuple(portal.adapter_allowed_domains or []),
                    login_name=account.login_name,
                    secret=secret or "",
                    metadata=deepcopy(task.metadata_snapshot),
                    authors=tuple(deepcopy(task.authors_snapshot)),
                    declarations=deepcopy(task.declarations),
                    files=tuple(uploads),
                    checkpoint=deepcopy(task.checkpoint),
                    journal_id=journal.id,
                    journal_name=journal.name,
                    portal_id=portal.id,
                    manuscript_version_id=task.manuscript_version_id,
                    session_state=session_state,
                    task_id=task.id,
                    checkpoint_callback=(
                        lambda value: self.save_agent_checkpoint(task.id, value)
                    ),
                    final_submission_authorized=confirmation is not None,
                    final_action_callback=(
                        lambda: self._start_final_submit(task.id)
                    ),
                )
                adapter = self._adapter(task, portal)
                setattr(adapter, "worker_id", self.worker_id)
                setattr(adapter, "session_reference_at_start", account.session_ref)
                return _Execution(
                    adapter=adapter,
                    adapter_code=task.adapter_code,
                    context=context,
                    confirmation=confirmation,
                    expected_summary=expected_summary,
                    temporary_directory=temporary_directory,
                )
        except Exception:
            if adapter is not None:
                self._close_adapter(adapter)
            if temporary_directory is not None:
                shutil.rmtree(temporary_directory, ignore_errors=True)
            raise

    def _renew_preparation_lease(self, task_id: str) -> None:
        """Close the construction-to-adapter handoff with a valid owned lease."""
        now = utc_now()
        with Session(bind=self.engine) as session:
            renewed = session.execute(
                update(SubmissionTask)
                .where(
                    SubmissionTask.id == task_id,
                    SubmissionTask.worker_id == self.worker_id,
                    SubmissionTask.task_status == "PROCESSING",
                    SubmissionTask.cancel_requested.is_(False),
                    SubmissionTask.last_external_action.is_(None),
                    SubmissionTask.lease_expires_at > now,
                )
                .values(
                    lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                    last_heartbeat_at=now,
                    last_activity_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if renewed.rowcount != 1:
                session.rollback()
                cancelled = session.scalar(
                    select(SubmissionTask.cancel_requested).where(
                        SubmissionTask.id == task_id,
                        SubmissionTask.worker_id == self.worker_id,
                    )
                )
                if cancelled:
                    raise TaskCancelled()
                raise TaskLeaseLost()
            session.commit()

    def _start_final_submit(self, task_id: str) -> None:
        now = utc_now()
        with Session(bind=self.engine, expire_on_commit=False) as session:
            task = session.get(SubmissionTask, task_id)
            if task is None:
                raise TaskLeaseLost()
            account = session.scalar(
                select(JournalAccount)
                .where(JournalAccount.id == task.journal_account_id)
                .with_for_update()
            )
            if account is None or account.status != "active":
                raise AdapterExecutionError(
                    "journal account is unavailable",
                    retryable=False,
                    code="SUBMISSION_PREREQUISITE_INVALID",
                )
            locked_task = session.scalar(
                select(SubmissionTask)
                .where(SubmissionTask.id == task_id)
                .with_for_update()
            )
            if locked_task is None:
                raise TaskLeaseLost()
            submission = self._lock_submission(session, locked_task.submission_id)
            if submission.status != "awaiting_confirmation":
                raise AdapterExecutionError(
                    "business submission is not awaiting final confirmation",
                    retryable=False,
                    code="INVALID_SUBMISSION_STATE",
                )
            self._ensure_owned(locked_task)
            confirmation = session.scalar(
                select(SubmissionConfirmation)
                .where(
                    SubmissionConfirmation.submission_task_id == locked_task.id,
                    SubmissionConfirmation.action_type == FINAL_SUBMIT_ACTION,
                    SubmissionConfirmation.consumed_at.is_not(None),
                )
                .order_by(SubmissionConfirmation.created_at.desc())
                .limit(1)
            )
            self.workflow.validate_final_confirmation(locked_task, confirmation)
            result = session.execute(
                update(SubmissionTask)
                .where(
                    SubmissionTask.id == task_id,
                    SubmissionTask.worker_id == self.worker_id,
                    SubmissionTask.task_status == "PROCESSING",
                    SubmissionTask.cancel_requested.is_(False),
                    SubmissionTask.last_external_action.is_(None),
                    SubmissionTask.lease_expires_at > now,
                )
                .values(
                    last_external_action=FINAL_SUBMIT_STARTED,
                    current_step=FINAL_SUBMIT_STARTED,
                    lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                    last_heartbeat_at=now,
                    last_activity_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                session.rollback()
                raise TaskLeaseLost()
            self._audit(
                session,
                locked_task,
                action="submission.task.final_submit_started",
                result="success",
                before={"task_status": "PROCESSING"},
                after={
                    "task_status": "PROCESSING",
                    "current_step": FINAL_SUBMIT_STARTED,
                    "retryable": False,
                    "retry_count": locked_task.retry_count,
                },
            )
            session.commit()

    @staticmethod
    def _validate_preparation(result: PreparationResult) -> None:
        if (
            not isinstance(result, PreparationResult)
            or not isinstance(result.summary, dict)
            or not result.summary
            or not isinstance(result.checkpoint, dict)
            or not isinstance(result.evidence, tuple)
            or not result.evidence
            or not all(isinstance(item, EvidenceInput) for item in result.evidence)
        ):
            raise AdapterContractError("invalid preparation result")

    @staticmethod
    def _validate_receipt(receipt: SubmissionReceipt) -> None:
        if (
            not isinstance(receipt, SubmissionReceipt)
            or not isinstance(receipt.external_manuscript_id, str)
            or not receipt.external_manuscript_id.strip()
            or len(receipt.external_manuscript_id) > 255
            or (
                receipt.external_status is not None
                and (
                    not isinstance(receipt.external_status, str)
                    or len(receipt.external_status) > 255
                )
            )
            or not isinstance(receipt.evidence, tuple)
            or not receipt.evidence
            or not all(isinstance(item, EvidenceInput) for item in receipt.evidence)
        ):
            raise AdapterContractError("invalid submission receipt")

    def _cleanup_orphans(self, records: list[SubmissionEvidence]) -> None:
        for record in records:
            try:
                with Session(bind=self.engine) as cleanup_session:
                    persisted = cleanup_session.get(SubmissionEvidence, record.id)
                    if persisted is None:
                        SubmissionEvidenceService(
                            cleanup_session, storage=self.storage
                        ).remove_orphan(record)
            except (OSError, ValueError):
                logger.error("could not clean an uncommitted submission evidence file")

    def _save_preparation(
        self, task_id: str, result: PreparationResult
    ) -> None:
        records: list[SubmissionEvidence] = []
        try:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                claimed = session.get(SubmissionTask, task_id)
                if claimed is None:
                    raise TaskLeaseLost()
                self._lock_submission(session, claimed.submission_id)
                task = session.scalar(
                    select(SubmissionTask)
                    .where(SubmissionTask.id == task_id)
                    .with_for_update()
                )
                if task is None:
                    raise TaskLeaseLost()
                self._ensure_owned(task)
                if task.last_external_action is not None:
                    raise TaskLeaseLost()
                evidence_service = SubmissionEvidenceService(session, storage=self.storage)
                submission = self._set_business_status(
                    session,
                    task,
                    "awaiting_confirmation",
                    note="投稿材料已准备，等待最终提交确认",
                )
                for item in result.evidence:
                    records.append(
                        evidence_service.save(
                            submission=submission,
                            task=task,
                            kind=item.kind,
                            content_type=item.content_type,
                            content=item.content,
                        )
                    )
                now = utc_now()
                task.task_status = "NEEDS_SUBMISSION_CONFIRMATION"
                task.current_step = "AWAITING_FINAL_SUBMIT_CONFIRMATION"
                task.confirmation_summary = deepcopy(result.summary)
                task.checkpoint = {
                    **deepcopy(task.checkpoint),
                    **deepcopy(result.checkpoint),
                }
                task.external_evidence_ref = records[-1].id
                task.browser_handoff_id = None
                task.retryable = False
                task.available_at = now
                task.worker_id = None
                task.lease_expires_at = None
                task.last_heartbeat_at = now
                task.last_activity_at = now
                task.completed_at = None
                task.error_code = None
                task.error_message = None
                self._audit(
                    session,
                    task,
                    action="submission.task.prepared",
                    result="success",
                    before={"task_status": "PROCESSING"},
                    after={
                        "task_status": task.task_status,
                        "current_step": task.current_step,
                        "retryable": False,
                        "retry_count": task.retry_count,
                    },
                )
                session.commit()
        except Exception:
            self._cleanup_orphans(records)
            raise

    def _save_receipt(self, task_id: str, receipt: SubmissionReceipt) -> None:
        records: list[SubmissionEvidence] = []
        try:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                claimed = session.get(SubmissionTask, task_id)
                if claimed is None:
                    raise TaskLeaseLost()
                submission = self._lock_submission(session, claimed.submission_id)
                task = session.scalar(
                    select(SubmissionTask)
                    .where(SubmissionTask.id == task_id)
                    .with_for_update()
                )
                if task is None:
                    raise TaskLeaseLost()
                self._ensure_owned(task)
                if task.last_external_action != FINAL_SUBMIT_STARTED:
                    raise TaskLeaseLost()
                evidence_service = SubmissionEvidenceService(session, storage=self.storage)
                for item in receipt.evidence:
                    records.append(
                        evidence_service.save(
                            submission=submission,
                            task=task,
                            kind=item.kind,
                            content_type=item.content_type,
                            content=item.content,
                        )
                    )
                now = utc_now()
                previous = submission.status
                if previous != "awaiting_confirmation":
                    raise AdapterContractError(
                        "business submission changed before receipt persistence"
                    )
                submission.status = "submitted"
                submission.external_manuscript_id = receipt.external_manuscript_id
                submission.external_status = receipt.external_status
                submission.submitted_at = now
                submission.last_checked_at = now
                session.add(
                    SubmissionStatusHistory(
                        submission_id=submission.id,
                        from_status=previous,
                        to_status="submitted",
                        source="automation",
                        task_id=task.id,
                        note="适配器已取得明确投稿成功回执",
                    )
                )
                task.task_status = "SUCCEEDED"
                task.current_step = "SUBMITTED"
                task.external_evidence_ref = records[-1].id
                task.retryable = False
                task.available_at = now
                task.worker_id = None
                task.lease_expires_at = None
                task.last_heartbeat_at = now
                task.last_activity_at = now
                task.completed_at = now
                task.error_code = None
                task.error_message = None
                self._audit(
                    session,
                    task,
                    action="submission.task.succeeded",
                    result="success",
                    before={"task_status": "PROCESSING"},
                    after={
                        "task_status": "SUCCEEDED",
                        "current_step": "SUBMITTED",
                        "retryable": False,
                        "retry_count": task.retry_count,
                    },
                )
                session.commit()
        except Exception:
            self._cleanup_orphans(records)
            raise

    @contextmanager
    def _heartbeat(self, task_id: str):
        stop = Event()
        interval = max(0.01, min(self.lease_seconds / 3, 30.0))

        def beat() -> None:
            while not stop.wait(interval):
                now = utc_now()
                with Session(bind=self.engine) as session:
                    renewed = session.execute(
                        update(SubmissionTask)
                        .where(
                            SubmissionTask.id == task_id,
                            SubmissionTask.worker_id == self.worker_id,
                            SubmissionTask.task_status == "PROCESSING",
                            SubmissionTask.cancel_requested.is_(False),
                            SubmissionTask.lease_expires_at > now,
                        )
                        .values(
                            lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                            last_heartbeat_at=now,
                            last_activity_at=now,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    if renewed.rowcount != 1:
                        session.rollback()
                        return
                    session.commit()

        thread = Thread(target=beat, name=f"submission-heartbeat-{task_id}", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=max(1.0, interval * 2))

    def execute_claimed(self, task_id: str) -> None:
        execution: _Execution | None = None
        try:
            with Session(bind=self.engine) as session:
                adapter_code = session.scalar(
                    select(SubmissionTask.adapter_code).where(
                        SubmissionTask.id == str(task_id)
                    )
                )
            if adapter_code is None:
                return
            require_submission_automation_enabled(adapter_code)
            execution = self._build_execution(str(task_id))
            with self._heartbeat(str(task_id)):
                if execution.confirmation is None:
                    self._renew_preparation_lease(str(task_id))
                    result = execution.adapter.prepare(execution.context)
                    self._validate_preparation(result)
                    self._save_preparation(str(task_id), result)
                else:
                    expected_summary = execution.expected_summary
                    if execution.adapter_code != "UNIVERSAL_AI":
                        self._start_final_submit(str(task_id))
                    receipt = execution.adapter.submit(
                        execution.context, deepcopy(expected_summary or {})
                    )
                    self._validate_receipt(receipt)
                    self._save_receipt(str(task_id), receipt)
        except TaskCancelled:
            self._save_failure(
                str(task_id), code="TASK_CANCELLED", retryable=False
            )
        except TaskLeaseLost:
            self._save_failure(
                str(task_id), code="TASK_LEASE_LOST", retryable=False
            )
        except SubmissionHandoffRequested as exc:
            if exc.handoff_id:
                self._save_handoff(str(task_id), exc)
            else:
                self._save_failure(
                    str(task_id), code=exc.code, retryable=False
                )
        except AdapterExecutionError as exc:
            if not (
                execution is not None
                and execution.confirmation is not None
                and self._save_preclick_failure(str(task_id), exc)
            ):
                self._save_failure(
                    str(task_id), code=exc.code, retryable=exc.retryable
                )
        except AppError as exc:
            self._save_failure(
                str(task_id), code=exc.code, retryable=False
            )
        except Exception as exc:
            logger.exception(
                "submission task failed with %s task_id=%s",
                type(exc).__name__,
                task_id,
            )
            execution_error = AdapterExecutionError(
                "submission execution failed",
                retryable=False,
                code="SUBMISSION_EXECUTION_FAILED",
            )
            if not (
                execution is not None
                and execution.confirmation is not None
                and self._save_preclick_failure(str(task_id), execution_error)
            ):
                self._save_failure(
                    str(task_id), code="SUBMISSION_EXECUTION_FAILED", retryable=False
                )
        finally:
            if execution is not None:
                self._persist_adapter_session(str(task_id), execution.adapter)
                self._close_adapter(execution.adapter)
                shutil.rmtree(execution.temporary_directory, ignore_errors=True)

    def _retry_delay(self, retry_count: int) -> int:
        exponent = min(max(retry_count - 1, 0), 31)
        base = min(
            self.retry_base_seconds * (2**exponent), self.max_retry_delay_seconds
        )
        bound = base * self.retry_jitter_ratio
        jittered = base + random.uniform(-bound, bound)
        return max(0, min(self.max_retry_delay_seconds, round(jittered)))

    def _link_required_registration(
        self, session: Session, task: SubmissionTask
    ) -> None:
        account = session.get(JournalAccount, task.journal_account_id)
        submission = session.get(Submission, task.submission_id)
        portal = session.get(JournalSubmissionPortal, task.portal_id)
        journal = session.get(Journal, submission.journal_id) if submission else None
        user = session.get(User, task.created_by) if task.created_by else None
        task.task_status = "NEEDS_MANUAL_ACTION"
        task.current_step = "ACCOUNT_LOGIN_FAILED"
        task.retryable = False
        task.completed_at = None
        if not (account and submission and portal and journal and user):
            return
        account.status = "pending_verification"
        if task.registration_task_id is not None:
            linked = session.scalar(
                select(RegistrationTask)
                .where(RegistrationTask.id == task.registration_task_id)
                .with_for_update()
            )
            if linked is not None and linked.task_status in {
                "PENDING",
                "PROCESSING",
                "READY_TO_SUBMIT",
                "NEEDS_MANUAL_ACTION",
            }:
                task.current_step = "WAITING_FOR_ACCOUNT_REGISTRATION"
                return
            if linked is not None and linked.task_status != "REGISTERED":
                task.current_step = "ACCOUNT_REGISTRATION_RECHECK_REQUIRED"
                return
            if linked is not None:
                # A terminal registration cannot be replayed or silently replaced.
                task.current_step = "ACCOUNT_REGISTRATION_RECHECK_REQUIRED"
                return
        try:
            SubmissionPreparationService(
                session, user, f"submission-registration:{task.id}"
            ).link_required_registration(
                submission=submission,
                publisher_id=journal.publisher_id,
                account=account,
                portal=portal,
                task=task,
            )
        except AppError:
            # Never leave an ownerless PROCESSING row after consent failure.
            task.task_status = "NEEDS_MANUAL_ACTION"
            task.current_step = "ACCOUNT_LOGIN_FAILED"
            task.retryable = False
            task.completed_at = None

    def _save_preclick_failure(
        self, task_id: str, error: AdapterExecutionError
    ) -> bool:
        with Session(bind=self.engine, expire_on_commit=False) as session:
            task = session.scalar(
                select(SubmissionTask)
                .where(SubmissionTask.id == str(task_id))
                .with_for_update()
            )
            if task is None or task.last_external_action is not None:
                return False
            self._ensure_owned(task)
            now = utc_now()
            task.task_status = "NEEDS_SUBMISSION_CONFIRMATION"
            task.current_step = "AWAITING_FINAL_SUBMIT_CONFIRMATION"
            task.browser_handoff_id = None
            task.retryable = False
            task.available_at = now
            task.worker_id = None
            task.lease_expires_at = None
            task.last_heartbeat_at = now
            task.last_activity_at = now
            task.completed_at = None
            task.error_code = error.code
            task.error_message = "最终提交前校验未通过，请核对后重新确认"
            self._audit(
                session,
                task,
                action="submission.task.preclick_validation_failed",
                result="failure",
                before={"task_status": "PROCESSING", "current_step": "FINAL_SUBMIT_AUTHORIZED"},
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": False,
                    "error_code": error.code,
                },
                error_code=error.code,
            )
            session.commit()
            return True

    def _save_handoff(
        self, task_id: str, error: SubmissionHandoffRequested
    ) -> None:
        with Session(bind=self.engine, expire_on_commit=False) as session:
            claimed = session.get(SubmissionTask, str(task_id))
            if claimed is None:
                return
            self._lock_submission(session, claimed.submission_id)
            task = session.scalar(
                select(SubmissionTask)
                .where(SubmissionTask.id == str(task_id))
                .with_for_update()
            )
            if task is None:
                raise TaskLeaseLost()
            self._ensure_owned(task)
            now = utc_now()
            before = {"task_status": task.task_status, "current_step": task.current_step}
            task.task_status = "NEEDS_MANUAL_ACTION"
            task.current_step = error.code
            task.browser_handoff_id = error.handoff_id
            task.retryable = False
            task.available_at = now
            task.worker_id = None
            task.lease_expires_at = None
            task.last_heartbeat_at = now
            task.last_activity_at = now
            task.completed_at = None
            task.error_code = error.code
            task.error_message = "需要在本机完成人工处理后恢复原投稿任务"
            self._audit(
                session,
                task,
                action="submission.task.handoff",
                result="success",
                before=before,
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "retryable": False,
                },
            )
            session.commit()

    def _save_failure(
        self, task_id: str, *, code: str, retryable: bool
    ) -> None:
        try:
            with Session(bind=self.engine, expire_on_commit=False) as session:
                claimed = session.get(SubmissionTask, task_id)
                if claimed is None:
                    return
                self._lock_submission(session, claimed.submission_id)
                task = session.scalar(
                    select(SubmissionTask)
                    .where(SubmissionTask.id == task_id)
                    .with_for_update()
                )
                if (
                    task is None
                    or task.worker_id != self.worker_id
                    or task.task_status != "PROCESSING"
                ):
                    return
                now = utc_now()
                if task.last_external_action is not None:
                    self._apply_unknown(session, task, code=code, now=now)
                    session.commit()
                    return
                if task.cancel_requested or code == "TASK_CANCELLED":
                    self._set_business_status(
                        session,
                        task,
                        "cancelled",
                        note="投稿自动化任务已取消",
                    )
                    task.task_status = "CANCELLED"
                    task.current_step = "CANCELLED"
                    task.cancel_requested = True
                    task.retryable = False
                    task.completed_at = now
                elif not self._lease_valid(task, now):
                    return
                elif code == "ACCOUNT_NOT_REGISTERED":
                    self._link_required_registration(session, task)
                    task.available_at = now
                elif code == "ACCOUNT_LOGIN_FAILED":
                    task.task_status = "NEEDS_MANUAL_ACTION"
                    task.current_step = code
                    task.retryable = False
                    task.available_at = now
                    task.completed_at = None
                else:
                    can_retry = retryable and task.retry_count < self.max_retries
                    task.task_status = "PENDING" if can_retry else "FAILED"
                    task.current_step = "RETRY_WAIT" if can_retry else "FAILED"
                    task.retryable = can_retry or retryable
                    task.available_at = now + timedelta(
                        seconds=self._retry_delay(task.retry_count) if can_retry else 0
                    )
                    task.completed_at = None if can_retry else now
                task.worker_id = None
                task.lease_expires_at = None
                task.last_heartbeat_at = now
                task.last_activity_at = now
                task.error_code = code
                task.error_message = (
                    "投稿任务已取消"
                    if task.task_status == "CANCELLED"
                    else "投稿自动化执行失败，请查看任务错误代码"
                )
                if task.task_status == "PENDING":
                    task.available_at = now + timedelta(
                        seconds=self._retry_delay(task.retry_count)
                    )
                elif task.task_status in {"FAILED", "CANCELLED"}:
                    task.available_at = now
                self._audit(
                    session,
                    task,
                    action="submission.task.failure",
                    result="failure",
                    before={"task_status": "PROCESSING", "retryable": False},
                    after={
                        "task_status": task.task_status,
                        "current_step": task.current_step,
                        "retryable": task.retryable,
                        "retry_count": task.retry_count,
                        "error_code": code,
                    },
                    error_code=code,
                )
                session.commit()
        except Exception:
            logger.error("could not persist submission task failure task_id=%s", task_id)

    def run_forever(
        self, *, poll_interval: float = 1.0, stop_event: Event | None = None
    ) -> None:
        stop = stop_event or Event()
        while not stop.is_set():
            if not self.run_one():
                stop.wait(poll_interval)
