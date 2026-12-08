"""Controlled staging and lifecycle for asynchronous manuscript archive imports."""

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import (
    Author,
    AuthorEmail,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
    utc_now,
)
from app.schemas.authors import AlternateName, AuthorCreate, EmailCreate
from app.schemas.manuscript_pipeline import (
    ConfirmImportResponse,
    ImportItemKind,
    ImportItemReviewResponse,
    ImportJobPage,
    ImportJobResponse,
    ImportReviewResponse,
    MetadataCandidateReviewResponse,
    ReviewCandidateUpdate,
    ReviewItemUpdate,
)
from app.schemas.manuscripts import (
    ManuscriptAuthorInput,
    ManuscriptAuthorsUpdate,
    ManuscriptCreate,
    ManuscriptUpdate,
    ManuscriptVersionCreate,
)
from app.repositories.authorizations import AuthorizationRepository
from app.services.authors import AuthorService, EmailService, normalize_comparison
from app.services.file_validation import UnsupportedFileType
from app.services.files import FileService
from app.services.document_extraction import redact_text_credentials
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


class _TransactionalManuscriptService(ManuscriptService):
    def _commit(self) -> None:
        self.db.flush()


class _TransactionalAuthorService(AuthorService):
    def _commit(self) -> None:
        self.db.flush()


class _TransactionalEmailService(EmailService):
    def _commit(self) -> None:
        self.db.flush()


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

    def list_job_page(
        self, *, page: int, page_size: int, active_only: bool
    ) -> ImportJobPage:
        if not self._role_allows(Permission.MANUSCRIPT_READ):
            return ImportJobPage(items=[], page=page, page_size=page_size, total=0)
        predicates: list[ColumnElement[bool]] = []
        if active_only:
            predicates.append(
                ManuscriptImportJob.status.in_(
                    ["PENDING", "PROCESSING", "AWAITING_REVIEW", "FAILED"]
                )
            )
        if "system_admin" not in self._roles():
            predicates.append(
                AuthorizationRepository.active_grant_query(
                    user_id=self.user.id,
                    author_id=ManuscriptImportJob.owner_author_id,
                    permission=Permission.MANUSCRIPT_READ.value,
                    now_utc=utc_now(),
                ).exists()
            )
        statement = select(ManuscriptImportJob).where(*predicates)
        count_statement = select(ManuscriptImportJob.id).where(*predicates)
        total = self.db.scalar(
            select(func.count()).select_from(count_statement.subquery())
        )
        jobs = self.db.scalars(
            statement.order_by(
                ManuscriptImportJob.updated_at.desc(), ManuscriptImportJob.id.asc()
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return ImportJobPage(
            items=[ImportJobResponse.model_validate(job) for job in jobs],
            page=page,
            page_size=page_size,
            total=total or 0,
        )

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

    def get_review(self, job_id: str) -> ImportReviewResponse:
        job = self.get_job(job_id)
        items = self.db.scalars(
            select(ManuscriptImportItem)
            .where(ManuscriptImportItem.job_id == job.id)
            .order_by(ManuscriptImportItem.member_name.asc())
        ).all()
        item_map = {item.id: item for item in items}
        candidates = self.db.scalars(
            select(ManuscriptMetadataCandidate)
            .where(ManuscriptMetadataCandidate.job_id == job.id)
            .order_by(ManuscriptMetadataCandidate.field_path.asc(), ManuscriptMetadataCandidate.created_at.asc())
        ).all()
        accepted_main = [
            item for item in items
            if item.kind == "MAIN_MANUSCRIPT" and item.review_status in {"ACCEPTED", "EDITED"}
        ]
        issues: list[str] = []
        if len(accepted_main) != 1:
            issues.append("请选择并确认唯一的主稿件")
        accepted_fields = {
            candidate.field_path
            for candidate in candidates
            if candidate.review_status in {"ACCEPTED", "EDITED"}
            and not item_map[candidate.item_id].sensitive
        }
        for field in ("title", "abstract"):
            if field not in accepted_fields and job.manuscript_id is None:
                issues.append(f"缺少已确认的 {field}")
        return ImportReviewResponse(
            job=ImportJobResponse.model_validate(job),
            items=[ImportItemReviewResponse.model_validate(item) for item in items],
            candidates=[
                MetadataCandidateReviewResponse.model_validate(candidate)
                for candidate in candidates
                if not item_map[candidate.item_id].sensitive or candidate.safe_for_review
            ],
            requires_main_selection=bool(job.review_summary.get("requires_main_selection")),
            blocking_issues=issues,
            sensitive_message=(
                "检测到敏感信息，已隔离；敏感文件不会导入"
                if any(item.sensitive for item in items)
                else None
            ),
        )

    def update_item(
        self, job_id: str, item_id: str, payload: ReviewItemUpdate
    ) -> ManuscriptImportItem:
        job = self._get_mutable_job(job_id)
        if job.status != "AWAITING_REVIEW":
            raise AppError(409, "INVALID_IMPORT_STATE", "当前任务不在审核阶段")
        item = self.db.get(ManuscriptImportItem, item_id)
        if item is None or item.job_id != job.id:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        if item.sensitive and payload.kind not in {None, ImportItemKind.SENSITIVE_CREDENTIAL}:
            raise AppError(422, "SENSITIVE_ITEM_LOCKED", "敏感文件只能保持隔离")
        values = payload.model_dump(exclude_unset=True)
        for field, value in values.items():
            setattr(item, field, value.value if hasattr(value, "value") else value)
        self.db.commit()
        return item

    def update_candidate(
        self, job_id: str, candidate_id: str, payload: ReviewCandidateUpdate
    ) -> ManuscriptMetadataCandidate:
        job = self._get_mutable_job(job_id)
        if job.status != "AWAITING_REVIEW":
            raise AppError(409, "INVALID_IMPORT_STATE", "当前任务不在审核阶段")
        candidate = self.db.get(ManuscriptMetadataCandidate, candidate_id)
        if candidate is None or candidate.job_id != job.id:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        item = self.db.get(ManuscriptImportItem, candidate.item_id)
        if item is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        if item.sensitive and not candidate.safe_for_review:
            raise AppError(422, "SENSITIVE_ITEM_LOCKED", "未脱敏候选不能修改")
        if item.sensitive and "value" in payload.model_fields_set:
            serialized = json.dumps(payload.value, ensure_ascii=False)
            if "[REDACTED_" in redact_text_credentials(serialized):
                raise AppError(422, "SENSITIVE_VALUE_REJECTED", "候选修改不得包含凭据")
        if "matched_author_id" in payload.model_fields_set:
            if payload.matched_author_id is not None:
                _TransactionalAuthorService(
                    self.db, self.user, self.request_id
                ).require_readable_author(str(payload.matched_author_id))
            candidate.matched_author_id = (
                str(payload.matched_author_id) if payload.matched_author_id else None
            )
        if "value" in payload.model_fields_set:
            candidate.value_json = payload.value
            candidate.value_hash = hashlib.sha256(
                json.dumps(
                    payload.value, ensure_ascii=False, sort_keys=True, allow_nan=False
                ).encode()
            ).hexdigest()
        if payload.review_status is not None:
            candidate.review_status = payload.review_status
        elif "value" in payload.model_fields_set:
            candidate.review_status = "EDITED"
        candidate.reviewed_by = self.user.id
        candidate.reviewed_at = utc_now()
        if candidate.review_status in {"ACCEPTED", "EDITED"}:
            alternatives = self.db.scalars(
                select(ManuscriptMetadataCandidate).where(
                    ManuscriptMetadataCandidate.job_id == job.id,
                    ManuscriptMetadataCandidate.field_path == candidate.field_path,
                    ManuscriptMetadataCandidate.id != candidate.id,
                    ManuscriptMetadataCandidate.review_status.in_(["PENDING", "ACCEPTED", "EDITED"]),
                )
            ).all()
            for alternative in alternatives:
                alternative.review_status = "REJECTED"
                alternative.reviewed_by = self.user.id
                alternative.reviewed_at = utc_now()
        self.db.commit()
        return candidate

    def _resolve_author(self, value: dict) -> Author:
        reader = _TransactionalAuthorService(self.db, self.user, self.request_id)
        author = None
        if value.get("author_id"):
            author = reader.require_readable_author(str(value["author_id"]))
        elif value.get("orcid"):
            author = self.db.scalar(select(Author).where(Author.orcid == value["orcid"]))
        elif value.get("email"):
            email = self.db.scalar(
                select(AuthorEmail).where(
                    AuthorEmail.normalized_email == normalize_comparison(str(value["email"])),
                    AuthorEmail.deleted_at.is_(None),
                )
            )
            author = self.db.get(Author, email.author_id) if email else None
        elif value.get("display_name"):
            author = self.db.scalar(
                select(Author).where(Author.display_name == str(value["display_name"]))
            )
        if author is not None:
            return reader.require_readable_author(author.id)
        display_name = str(value.get("display_name") or "").strip()
        if not display_name:
            display_name = " ".join(
                str(value.get(field) or "") for field in ("given_name", "family_name")
            ).strip()
        if not display_name:
            raise AppError(422, "AUTHOR_DATA_INCOMPLETE", "新作者缺少显示姓名")
        alternate_names = [
            AlternateName.model_validate(
                {"display_name": name} if isinstance(name, str) else name
            )
            for name in value.get("alternate_names", [])
        ]
        response = reader.create(
            AuthorCreate(
                given_name=value.get("given_name"),
                middle_name=value.get("middle_name"),
                family_name=value.get("family_name"),
                display_name=display_name,
                alternate_names=alternate_names,
                orcid=value.get("orcid"),
                notes=value.get("biography"),
                confirm_identity_change=True,
            )
        )
        author = self.db.get(Author, str(response.id))
        if author is None:
            raise RuntimeError("created author is missing")
        if value.get("email"):
            email_service = _TransactionalEmailService(self.db, self.user, self.request_id)
            email_service.create(
                author.id,
                EmailCreate(
                    email=value["email"],
                    purpose="communication",
                    is_primary=True,
                    confirm_email_binding=True,
                ),
            )
        return author

    def _author_entries(
        self,
        candidates: list[ManuscriptMetadataCandidate],
        owner_author_id: str,
    ) -> list[ManuscriptAuthorInput] | None:
        structured = [
            candidate.value_json
            for candidate in candidates
            if candidate.field_path == "authors"
            and candidate.review_status in {"ACCEPTED", "EDITED"}
        ]
        matched = sorted(
            (
                candidate.matched_author_id
                for candidate in candidates
                if candidate.matched_author_id
                and candidate.review_status in {"ACCEPTED", "EDITED"}
            ),
            key=str,
        )
        if not structured and not matched:
            return None
        values = structured[-1] if structured else []
        if not isinstance(values, list):
            raise AppError(422, "AUTHOR_DATA_INVALID", "作者候选必须是列表")
        entries: list[ManuscriptAuthorInput] = []
        seen: set[str] = set()
        for value in values:
            if not isinstance(value, dict):
                raise AppError(422, "AUTHOR_DATA_INVALID", "作者候选格式无效")
            author = self._resolve_author(value)
            if author.id in seen:
                continue
            seen.add(author.id)
            entries.append(
                ManuscriptAuthorInput(
                    author_id=UUID(author.id),
                    position=len(entries) + 1,
                    is_corresponding=bool(value.get("is_corresponding")),
                )
            )
        if not entries:
            entries.append(
                ManuscriptAuthorInput(
                    author_id=UUID(owner_author_id),
                    position=1,
                    is_corresponding=True,
                )
            )
            seen.add(owner_author_id)
        for author_id in matched:
            if author_id in seen:
                continue
            seen.add(author_id)
            entries.append(
                ManuscriptAuthorInput(
                    author_id=UUID(author_id),
                    position=len(entries) + 1,
                    is_corresponding=False,
                )
            )
        return entries

    @staticmethod
    def _file_type(item: ManuscriptImportItem) -> str:
        return {
            "MAIN_MANUSCRIPT": "main_manuscript",
            "COVER_LETTER": "cover_letter",
            "CONFLICT_OF_INTEREST": "conflict_of_interest",
            "AUTHOR_CONTRIBUTION": "author_contribution",
            "ETHICS_STATEMENT": "ethics_statement",
            "ETHICS_EVIDENCE": "ethics_evidence",
            "PERMISSION": "permission",
            "PERMISSION_EVIDENCE": "permission_evidence",
            "HIGHLIGHTS": "highlights",
            "GRAPHICAL_ABSTRACT": "graphical_abstract",
            "FIGURE": "figure",
            "TABLE": "table",
            "SUPPLEMENT": "supplement",
        }.get(item.kind, "other")

    def confirm_import(self, job_id: str) -> ConfirmImportResponse:
        job = self.db.scalar(
            select(ManuscriptImportJob)
            .where(ManuscriptImportJob.id == job_id)
            .with_for_update()
        )
        if job is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        permission = (
            Permission.MANUSCRIPT_UPDATE if job.manuscript_id else Permission.MANUSCRIPT_CREATE
        )
        self._require_manuscript_access(job.owner_author_id, permission)
        if job.status == "COMPLETED" and job.manuscript_id:
            generation = self.db.scalar(
                select(ManuscriptGenerationJob).where(
                    ManuscriptGenerationJob.manuscript_id == job.manuscript_id,
                    ManuscriptGenerationJob.idempotency_key == f"import:{job.id}",
                )
            )
            if generation is not None:
                return ConfirmImportResponse(
                    job_id=UUID(job.id),
                    manuscript_id=UUID(job.manuscript_id),
                    manuscript_version_id=UUID(generation.manuscript_version_id),
                    generation_job_id=UUID(generation.id),
                )
        if job.status != "AWAITING_REVIEW":
            raise AppError(409, "INVALID_IMPORT_STATE", "当前导入任务不能确认")
        items = self.db.scalars(
            select(ManuscriptImportItem).where(ManuscriptImportItem.job_id == job.id)
        ).all()
        main = [
            item for item in items
            if item.kind == "MAIN_MANUSCRIPT"
            and item.review_status in {"ACCEPTED", "EDITED"}
            and not item.sensitive
        ]
        if len(main) != 1:
            raise AppError(409, "MAIN_MANUSCRIPT_REQUIRED", "请选择并确认唯一的主稿件")
        candidates = self.db.scalars(
            select(ManuscriptMetadataCandidate).where(ManuscriptMetadataCandidate.job_id == job.id)
        ).all()
        accepted = [
            candidate for candidate in candidates
            if candidate.review_status in {"ACCEPTED", "EDITED"}
        ]
        values = {candidate.field_path: candidate.value_json for candidate in accepted}
        if not values.get("title") or not values.get("abstract"):
            raise AppError(422, "REQUIRED_METADATA_MISSING", "标题和摘要必须确认")
        file_service = FileService(self.db, self.user, self.request_id)
        registered = []
        commit_started = False
        try:
            authors = self._author_entries(accepted, job.owner_author_id)
            manuscript_service = _TransactionalManuscriptService(
                self.db, self.user, self.request_id
            )
            if job.manuscript_id is None:
                manuscript_response = manuscript_service.create(
                    ManuscriptCreate.model_validate({
                        "owner_author_id": job.owner_author_id,
                        "title": values["title"],
                        "abstract": values["abstract"],
                        "keywords": values.get("keywords", []),
                        "article_type": values.get("article_type") or "research",
                        "language": values.get("language") or "en",
                        "authors": authors,
                        **{
                            key: value for key, value in values.items()
                            if key in {
                                "subject_field", "funding_statement", "funding_number", "funding_name",
                                "publication_statement", "acknowledgements", "author_contributions",
                                "clinical_trial_number", "conflict_of_interest_statement",
                                "ethics_statement", "data_availability_statement", "notes",
                            }
                        },
                    })
                )
                manuscript_id = str(manuscript_response.id)
                version_id = str(manuscript_response.current_version_id)
            else:
                manuscript_id = job.manuscript_id
                manuscript_service.update(
                    manuscript_id,
                    ManuscriptUpdate.model_validate({
                        **{
                            key: value for key, value in values.items()
                            if key in {
                                "title", "abstract", "keywords", "article_type", "subject_field", "language",
                                "funding_statement", "funding_number", "funding_name", "publication_statement",
                                "acknowledgements", "author_contributions", "clinical_trial_number",
                                "conflict_of_interest_statement", "ethics_statement",
                                "data_availability_statement", "notes",
                            }
                        }
                    }),
                )
                if authors is not None:
                    manuscript_service.replace_authors(
                        manuscript_id,
                        ManuscriptAuthorsUpdate(
                            authors=authors, confirm_authorship_change=True
                        ),
                    )
                version = manuscript_service.create_version(
                    manuscript_id,
                    ManuscriptVersionCreate(
                        label="压缩包导入", change_note="确认压缩包拆分与工作元数据"
                    ),
                )
                version_id = str(version.id)
            for item in items:
                if (
                    item.sensitive
                    or item.review_status not in {"ACCEPTED", "EDITED"}
                    or not item.parser_ref
                ):
                    continue
                try:
                    record = file_service.register_staged_member(
                        manuscript_id=manuscript_id,
                        version_id=version_id,
                        source_path=Path(item.parser_ref),
                        filename=item.display_name,
                        declared_mime=item.mime_type,
                        file_type=self._file_type(item),
                        display_name=item.display_name,
                    )
                except UnsupportedFileType:
                    raise AppError(
                        415,
                        "UNSUPPORTED_FILE_TYPE",
                        f"文件 {item.display_name} 未通过安全校验，请改选或拒绝该文件",
                    ) from None
                item.source_file_id = record.id
                registered.append(record)
            generation = ManuscriptGenerationJob(
                manuscript_id=manuscript_id,
                manuscript_version_id=version_id,
                idempotency_key=f"import:{job.id}",
                status="PENDING",
                current_step="QUEUED",
                available_at=utc_now(),
                created_by=self.user.id,
            )
            self.db.add(generation)
            self.db.flush()
            job.manuscript_id = manuscript_id
            job.status = "COMPLETED"
            job.current_step = "COMPLETED"
            job.completed_at = utc_now()
            job.retryable = False
            job.review_summary = {**job.review_summary, "committed": True}
            self.audit.record(
                actor_user_id=self.user.id,
                actor_type="user",
                category="business",
                action="manuscript.import.confirm",
                target_type="manuscript_import_job",
                target_id=job.id,
                author_id=job.owner_author_id,
                request_id=self.request_id,
                result="success",
                after={"status": job.status, "manuscript_id": manuscript_id},
                allowed_fields={"status", "manuscript_id"},
            )
            commit_started = True
            self.db.commit()
            return ConfirmImportResponse(
                job_id=UUID(job.id),
                manuscript_id=UUID(manuscript_id),
                manuscript_version_id=UUID(version_id),
                generation_job_id=UUID(generation.id),
            )
        except Exception as exc:
            if commit_started:
                for record in registered:
                    file_service._record_unknown(
                        file_id=record.id,
                        relative=Path(record.storage_path),
                        sha256=record.sha256,
                        event="unknown_commit",
                    )
            else:
                self.db.rollback()
                for record in registered:
                    file_service._compensate_certain_rollback(
                        file_id=record.id,
                        relative=Path(record.storage_path),
                        final=file_service.storage.resolve(record.storage_path),
                        sha256=record.sha256,
                    )
            if isinstance(exc, AppError):
                raise
            raise AppError(500, "IMPORT_COMMIT_FAILED", "确认导入失败，未写入不完整稿件") from None
