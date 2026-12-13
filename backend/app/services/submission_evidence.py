"""Validated, content-addressed evidence files for authorized submissions."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Submission, SubmissionEvidence, SubmissionTask
from app.schemas.submissions import (
    SubmissionEvidenceListResponse,
    SubmissionEvidenceResponse,
)
from app.services.storage import StorageService

MAX_EVIDENCE_SIZE = 10 * 1024 * 1024
_ALLOWED_CONTENT_TYPES = frozenset({"image/png", "application/json", "text/plain"})
_FORBIDDEN_JSON_KEY_FRAGMENTS = frozenset({"password", "cookie", "token"})
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _not_found() -> AppError:
    return AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")


def _integrity_error() -> AppError:
    return AppError(409, "EVIDENCE_INTEGRITY_ERROR", "证据缺失或完整性校验失败")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _validate_json(value) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = "".join(
                character for character in key.casefold() if character.isalnum()
            )
            if any(
                fragment in normalized
                for fragment in _FORBIDDEN_JSON_KEY_FRAGMENTS
            ):
                raise AppError(
                    422,
                    "EVIDENCE_CONTENT_INVALID",
                    "JSON 证据不得包含密码、Cookie 或令牌键",
                )
            _validate_json(item)
    elif isinstance(value, list):
        for item in value:
            _validate_json(item)


def _validate_content(content_type: str, content: bytes) -> None:
    if content_type not in _ALLOWED_CONTENT_TYPES:
        raise AppError(422, "EVIDENCE_TYPE_INVALID", "不支持的证据类型")
    if not content or len(content) > MAX_EVIDENCE_SIZE:
        raise AppError(422, "EVIDENCE_SIZE_INVALID", "证据文件为空或超过限制")
    try:
        if content_type == "image/png":
            if not content.startswith(_PNG_SIGNATURE):
                raise ValueError("PNG signature mismatch")
        elif content_type == "application/json":
            parsed = json.loads(content.decode("utf-8"))
            _validate_json(parsed)
        else:
            content.decode("utf-8")
    except AppError:
        raise
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
        raise AppError(
            422, "EVIDENCE_CONTENT_INVALID", "证据内容与声明类型不匹配"
        ) from None


class SubmissionEvidenceService:
    def __init__(self, db: Session, *, storage: StorageService | None = None):
        self.db = db
        self.storage = storage or StorageService()

    def save(
        self,
        *,
        submission: Submission,
        task: SubmissionTask | None,
        kind: str,
        content_type: str,
        content: bytes,
    ) -> SubmissionEvidence:
        _validate_content(content_type, content)
        if not kind or not kind.strip() or len(kind) > 64:
            raise AppError(422, "VALIDATION_ERROR", "证据类型标识不能为空且不得超过 64 字")
        submission_id = str(submission.id)
        if task is not None and task.submission_id != submission_id:
            raise AppError(
                422, "EVIDENCE_TASK_MISMATCH", "证据任务必须属于当前投稿"
            )

        record_id = str(uuid4())
        relative = self.storage.evidence_relative_path(
            submission_id, record_id, content_type
        )
        target = self.storage.resolve(relative)
        created = False
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            if hasattr(os, "O_CLOEXEC"):
                flags |= os.O_CLOEXEC
            descriptor = os.open(target, flags, 0o600)
            created = True
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            record = SubmissionEvidence(
                id=record_id,
                submission_id=submission_id,
                submission_task_id=task.id if task else None,
                kind=kind,
                content_type=content_type,
                storage_path=relative.as_posix(),
                sha256=hashlib.sha256(content).hexdigest(),
                evidence_metadata={"size_bytes": len(content)},
            )
            self.db.add(record)
            self.db.flush()
            return record
        except Exception:
            self.db.rollback()
            if created:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

    def open(
        self, submission_id: str, evidence_id: str
    ) -> tuple[SubmissionEvidence, bytes]:
        record = self.db.scalar(
            select(SubmissionEvidence).where(
                SubmissionEvidence.id == evidence_id,
                SubmissionEvidence.submission_id == submission_id,
            )
        )
        if record is None:
            raise _not_found()
        try:
            expected = self.storage.evidence_relative_path(
                submission_id, evidence_id, record.content_type
            ).as_posix()
            if record.storage_path != expected:
                raise _integrity_error()
            size = record.evidence_metadata.get("size_bytes")
            if (
                not isinstance(size, int)
                or isinstance(size, bool)
                or not 0 < size <= MAX_EVIDENCE_SIZE
            ):
                raise _integrity_error()
            integrity, descriptor = self.storage.open_verified(
                expected, size, record.sha256
            )
            if integrity != "normal" or descriptor is None:
                raise _integrity_error()
            with os.fdopen(descriptor, "rb", closefd=True) as stream:
                content = stream.read(size + 1)
            if (
                len(content) != size
                or hashlib.sha256(content).hexdigest() != record.sha256
            ):
                raise _integrity_error()
            return record, content
        except AppError:
            raise
        except (OSError, ValueError, TypeError):
            raise _integrity_error() from None

    def remove_orphan(self, record: SubmissionEvidence) -> None:
        """Remove a new file only after its database insert is known to be absent."""
        expected = self.storage.evidence_relative_path(
            record.submission_id, record.id, record.content_type
        )
        if record.storage_path == expected.as_posix():
            self.storage.resolve(expected).unlink(missing_ok=True)

    def list(self, submission_id: str) -> SubmissionEvidenceListResponse:
        records = self.db.scalars(
            select(SubmissionEvidence)
            .where(SubmissionEvidence.submission_id == submission_id)
            .order_by(SubmissionEvidence.created_at, SubmissionEvidence.id)
        )
        return SubmissionEvidenceListResponse(
            items=[self.response(record) for record in records]
        )

    @staticmethod
    def response(record: SubmissionEvidence) -> SubmissionEvidenceResponse:        return SubmissionEvidenceResponse.model_validate(
            {
                "id": record.id,
                "submission_id": record.submission_id,
                "submission_task_id": record.submission_task_id,
                "kind": record.kind,
                "content_type": record.content_type,
                "sha256": record.sha256,
                "collected_at": _utc(record.collected_at),
                "created_at": _utc(record.created_at),
            }
        )
