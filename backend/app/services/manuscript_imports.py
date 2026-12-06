"""Controlled staging and lifecycle for asynchronous manuscript archive imports."""

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import ManuscriptImportJob, utc_now
from app.services.manuscripts import ManuscriptService
from app.services.permissions import Permission

_SUPPORTED_SUFFIXES = (".zip", ".rar", ".7z", ".tar.gz")


@dataclass(frozen=True)
class StagedArchive:
    reference: str
    sha256: str
    size_bytes: int


class ControlledArchiveStaging:
    def __init__(self, root: Path):
        self.root = root

    def store(self, archive: UploadFile, max_bytes: int) -> StagedArchive:
        filename = (archive.filename or "").strip()
        if not filename.lower().endswith(_SUPPORTED_SUFFIXES):
            raise AppError(422, "UNSUPPORTED_ARCHIVE", "仅支持 ZIP、RAR、7z 和 tar.gz 压缩包")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = self.root / uuid4().hex
        directory.mkdir(mode=0o700)
        temporary = directory / ".upload"
        final = directory / "source.archive"
        digest = hashlib.sha256()
        size = 0
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(temporary, flags, 0o600)
            with os.fdopen(descriptor, "wb") as target:
                while chunk := archive.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise AppError(413, "ARCHIVE_TOO_LARGE", "压缩包超过允许的大小")
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise AppError(422, "EMPTY_ARCHIVE", "压缩包不能为空")
            os.replace(temporary, final)
            return StagedArchive(str(directory), digest.hexdigest(), size)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise

    @staticmethod
    def discard(reference: str) -> None:
        shutil.rmtree(reference, ignore_errors=True)


class ManuscriptImportService(ManuscriptService):
    def __init__(self, db: Session, user, request_id: str):
        super().__init__(db, user, request_id)
        settings = get_settings()
        root = settings.manuscript_staging_root or str(
            Path(settings.storage_root) / "manuscript-staging"
        )
        self.staging = ControlledArchiveStaging(Path(root))
        self.max_archive_bytes = settings.manuscript_archive_max_bytes

    def _require_owner_create(self, owner_author_id: str, manuscript_id: str | None) -> None:
        if manuscript_id is not None:
            manuscript = self.get_owned_manuscript(
                manuscript_id,
                Permission.MANUSCRIPT_UPDATE,
                Permission.MANUSCRIPT_FILE_MANAGE,
            )
            if manuscript.owner_author_id != owner_author_id:
                raise AppError(422, "VALIDATION_ERROR", "稿件所有者与导入作者不一致")
            self._require_mutable(manuscript)
            return
        self._require_manuscript_access(owner_author_id, Permission.MANUSCRIPT_CREATE)

    def create_archive_job(
        self,
        *,
        owner_author_id: str,
        manuscript_id: str | None,
        archive: UploadFile,
        idempotency_key: str,
    ) -> ManuscriptImportJob:
        self._require_owner_create(owner_author_id, manuscript_id)
        staged = self.staging.store(archive, self.max_archive_bytes)
        attached = False
        try:
            existing = self.db.scalar(
                select(ManuscriptImportJob)
                .where(
                    ManuscriptImportJob.owner_author_id == owner_author_id,
                    ManuscriptImportJob.idempotency_key == idempotency_key,
                )
                .with_for_update()
            )
            if existing is not None:
                if (
                    existing.archive_sha256 != staged.sha256
                    or existing.manuscript_id != manuscript_id
                ):
                    raise AppError(
                        409,
                        "IDEMPOTENCY_KEY_REUSED",
                        "相同幂等键已用于其他压缩包",
                    )
                self.staging.discard(staged.reference)
                return existing

            job = ManuscriptImportJob(
                manuscript_id=manuscript_id,
                owner_author_id=owner_author_id,
                original_filename=(archive.filename or "archive")[:255],
                archive_sha256=staged.sha256,
                staging_ref=staged.reference,
                idempotency_key=idempotency_key,
                status="PENDING",
                current_step="UPLOADED",
                progress=0,
                available_at=utc_now(),
            )
            self.db.add(job)
            self.db.flush()
            attached = True
            self.audit.record(
                actor_user_id=self.user.id,
                actor_type="user",
                category="business",
                action="manuscript.import.create",
                target_type="manuscript_import_job",
                target_id=job.id,
                author_id=owner_author_id,
                request_id=self.request_id,
                result="success",
                after={"status": job.status, "archive_sha256": job.archive_sha256},
                allowed_fields={"status", "archive_sha256"},
            )
            self.db.commit()
            return job
        except Exception:
            self.db.rollback()
            if not attached:
                self.staging.discard(staged.reference)
            raise

    def _get_job_record(self, job_id: str) -> ManuscriptImportJob:
        job = self.db.get(ManuscriptImportJob, job_id)
        if job is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        return job

    def get_job(self, job_id: str) -> ManuscriptImportJob:
        job = self._get_job_record(job_id)
        self._require_manuscript_access(job.owner_author_id, Permission.MANUSCRIPT_READ)
        return job

    def _get_mutable_job(self, job_id: str) -> ManuscriptImportJob:
        job = self._get_job_record(job_id)
        permission = (
            Permission.MANUSCRIPT_UPDATE
            if job.manuscript_id is not None
            else Permission.MANUSCRIPT_CREATE
        )
        self._require_manuscript_access(job.owner_author_id, permission)
        return job

    def cancel(self, job_id: str) -> ManuscriptImportJob:
        job = self._get_mutable_job(job_id)
        if job.status in {"COMPLETED", "CANCELLED"}:
            raise AppError(409, "INVALID_IMPORT_STATE", "当前导入任务不能取消")
        job.cancel_requested = True
        job.status = "CANCELLED"
        job.current_step = "CANCELLED"
        job.retryable = False
        job.completed_at = utc_now()
        self.db.commit()
        return job

    def retry(self, job_id: str) -> ManuscriptImportJob:
        job = self._get_mutable_job(job_id)
        if job.status != "FAILED" or not job.retryable:
            raise AppError(409, "INVALID_IMPORT_STATE", "当前导入任务不能重试")
        job.status = "PENDING"
        job.current_step = "RETRY_QUEUED"
        job.retryable = False
        job.cancel_requested = False
        job.last_error_code = None
        job.last_error_message = None
        job.available_at = utc_now()
        job.completed_at = None
        self.db.commit()
        return job
