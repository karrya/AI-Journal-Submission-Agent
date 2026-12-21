"""Versioned manuscript document generation, editing, and approval services."""

import hashlib
import json
from uuid import UUID

from pydantic import TypeAdapter
from typing import Protocol
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    FileFamily,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptGenerationJob,
    ManuscriptFile,
    utc_now,
)
from app.schemas.manuscript_pipeline import (
    AnonymousContent,
    DocumentContent,
    DocumentListResponse,
    DocumentStatus,
    DocumentType,
    DocumentUpdateRequest,
    DocumentVersionAction,
    GenerationJobResponse,
    ManuscriptContent,
    ManuscriptDocumentResponse,
    RenditionResponse,
)
from app.services.manuscripts import ManuscriptService
from app.services.document_templates import validate_for_approval
from app.services.permissions import Permission


class DocumentVersionCheck(Protocol):
    expected_version: int
    expected_content_hash: str


def content_hash(content: dict) -> str:
    return hashlib.sha256(
        json.dumps(content, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def document_file_type(document_type: DocumentType) -> str:
    return {
        DocumentType.MANUSCRIPT: "main_manuscript",
        DocumentType.TITLE_PAGE: "title_page",
        DocumentType.ANONYMOUS: "anonymous_manuscript",
        DocumentType.COVER_LETTER: "cover_letter",
        DocumentType.DECLARATION: "declaration",
        DocumentType.CONFLICT_OF_INTEREST: "conflict_of_interest",
        DocumentType.AUTHOR_CONTRIBUTION: "author_contribution",
        DocumentType.ETHICS: "ethics_statement",
        DocumentType.PERMISSION: "permission",
        DocumentType.HIGHLIGHTS: "highlights",
        DocumentType.GRAPHICAL_ABSTRACT: "graphical_abstract",
    }[document_type]


class ManuscriptDocumentService(ManuscriptService):
    def __init__(self, db: Session, user, request_id: str):
        super().__init__(db, user, request_id)

    @staticmethod
    def _documents_url(manuscript_id: str, version_id: str) -> str:
        return f"/api/v1/manuscripts/{manuscript_id}/versions/{version_id}/documents"

    def _generation_response(self, job: ManuscriptGenerationJob) -> GenerationJobResponse:
        return GenerationJobResponse.model_validate(
            {
                **{field: getattr(job, field) for field in (
                    "id", "manuscript_id", "manuscript_version_id", "status",
                    "current_step", "progress", "attempt_count", "retryable",
                    "created_at", "completed_at",
                )},
                "documents_url": self._documents_url(job.manuscript_id, job.manuscript_version_id),
                "target_document_id": job.target_document_id,
            }
        )

    def create_generation_job(
        self, manuscript_id: str, version_id: str, idempotency_key: str
    ) -> ManuscriptGenerationJob:
        self.get_owned_manuscript(manuscript_id, Permission.MANUSCRIPT_UPDATE)
        self.lock_current_version(manuscript_id, version_id)
        existing = self.db.scalar(
            select(ManuscriptGenerationJob).where(
                ManuscriptGenerationJob.manuscript_version_id == version_id,
                ManuscriptGenerationJob.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing
        initial = self.db.scalar(
            select(ManuscriptGenerationJob).where(
                ManuscriptGenerationJob.manuscript_version_id == version_id,
                ManuscriptGenerationJob.target_document_id.is_(None),
                ManuscriptGenerationJob.status == "PENDING",
            )
        )
        if initial is not None:
            return initial
        job = ManuscriptGenerationJob(
            manuscript_id=manuscript_id,
            manuscript_version_id=version_id,
            idempotency_key=idempotency_key,
            status="PENDING",
            current_step="QUEUED",
            available_at=utc_now(),
            created_by=self.user.id,
        )
        self.db.add(job)
        self.db.commit()
        return job

    def get_generation_job(self, job_id: str) -> ManuscriptGenerationJob:
        job = self.db.get(ManuscriptGenerationJob, job_id)
        if job is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        self.get_owned_manuscript(job.manuscript_id, Permission.MANUSCRIPT_READ)
        return job

    def cancel_generation(self, job_id: str) -> ManuscriptGenerationJob:
        job = self.get_generation_job(job_id)
        self.get_owned_manuscript(job.manuscript_id, Permission.MANUSCRIPT_UPDATE)
        if job.status == "COMPLETED":
            raise AppError(409, "INVALID_GENERATION_STATE", "已完成任务不能取消")
        job.status = "CANCELLED"
        job.current_step = "CANCELLED"
        job.cancel_requested = True
        job.retryable = False
        job.completed_at = utc_now()
        self.db.commit()
        return job

    def retry_generation(self, job_id: str) -> ManuscriptGenerationJob:
        job = self.get_generation_job(job_id)
        self.get_owned_manuscript(job.manuscript_id, Permission.MANUSCRIPT_UPDATE)
        if job.status != "FAILED" or not job.retryable:
            raise AppError(409, "INVALID_GENERATION_STATE", "当前生成任务不能重试")
        job.status = "PENDING"
        job.current_step = "RETRY_QUEUED"
        job.retryable = False
        job.cancel_requested = False
        job.available_at = utc_now()
        job.completed_at = None
        self.db.commit()
        return job

    def _renditions(self, document_id: str) -> list[RenditionResponse]:
        rows = self.db.scalars(
            select(ManuscriptDocumentRendition)
            .where(
                ManuscriptDocumentRendition.document_id == document_id,
                ManuscriptDocumentRendition.is_current.is_(True),
            )
            .order_by(ManuscriptDocumentRendition.created_at.asc())
        ).all()
        return [RenditionResponse.model_validate(row) for row in rows]

    def _document_response(self, document: ManuscriptDocument) -> ManuscriptDocumentResponse:
        return ManuscriptDocumentResponse.model_validate(
            {
                **{field: getattr(document, field) for field in (
                    "id", "manuscript_id", "manuscript_version_id", "document_type",
                    "logical_version", "content", "content_hash", "template_version",
                    "status", "validation_issues", "parent_id", "approved_by",
                    "approved_at", "created_at",
                )},
                "renditions": self._renditions(document.id),
            }
        )

    def _get_document(
        self, document_id: str, *, lock: bool = False, write: bool = False
    ) -> ManuscriptDocument:
        statement = select(ManuscriptDocument).where(ManuscriptDocument.id == document_id)
        if lock:
            statement = statement.with_for_update()
        document = self.db.scalar(statement)
        if document is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        self.get_owned_manuscript(
            document.manuscript_id,
            Permission.MANUSCRIPT_UPDATE if write else Permission.MANUSCRIPT_READ,
        )
        return document

    def get_document(self, document_id: str) -> ManuscriptDocumentResponse:
        return self._document_response(self._get_document(document_id))

    def list_documents(
        self, manuscript_id: str, version_id: str, *, include_history: bool = False
    ) -> DocumentListResponse:
        self.get_owned_manuscript(manuscript_id, Permission.MANUSCRIPT_READ)
        version = self.repository.get_version(
            manuscript_id=manuscript_id, version_id=version_id
        )
        if version is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
        records = self.db.scalars(
            select(ManuscriptDocument)
            .where(
                ManuscriptDocument.manuscript_id == manuscript_id,
                ManuscriptDocument.manuscript_version_id == version_id,
            )
            .order_by(ManuscriptDocument.created_at.asc())
        ).all()
        latest: dict[str, ManuscriptDocument] = {}
        for record in records:
            current = latest.get(record.document_type)
            if current is None or record.logical_version > current.logical_version:
                latest[record.document_type] = record
        if include_history:
            ordered = sorted(
                records,
                key=lambda item: (
                    list(DocumentType).index(DocumentType(item.document_type)),
                    item.logical_version,
                ),
            )
        else:
            ordered = sorted(
                latest.values(),
                key=lambda item: list(DocumentType).index(DocumentType(item.document_type)),
            )
        return DocumentListResponse(
            items=[self._document_response(record) for record in ordered]
        )

    @staticmethod
    def _check_version(document: ManuscriptDocument, action: DocumentVersionCheck) -> None:
        if document.status == "SUPERSEDED" or document.logical_version != action.expected_version:
            raise AppError(409, "DOCUMENT_VERSION_CONFLICT", "文档版本已变化，请刷新")
        if action.expected_content_hash != document.content_hash:
            raise AppError(409, "DOCUMENT_VERSION_CONFLICT", "文档内容已变化，请刷新")

    def _new_child(self, document: ManuscriptDocument, content: dict) -> ManuscriptDocument:
        latest_version = max(
            row.logical_version
            for row in self.db.scalars(
                select(ManuscriptDocument).where(
                    ManuscriptDocument.manuscript_version_id == document.manuscript_version_id,
                    ManuscriptDocument.document_type == document.document_type,
                )
            ).all()
        )
        child = ManuscriptDocument(
            manuscript_id=document.manuscript_id,
            manuscript_version_id=document.manuscript_version_id,
            document_type=document.document_type,
            logical_version=latest_version + 1,
            content=content,
            content_hash=content_hash(content),
            template_version=document.template_version,
            source_hash=document.source_hash,
            status=DocumentStatus.DRAFT.value,
            validation_issues=[],
            parent_id=document.id,
            created_by=self.user.id,
        )
        self.db.add(child)
        self.db.flush()
        document.status = DocumentStatus.SUPERSEDED.value
        return child

    def _queue_document(
        self, document: ManuscriptDocument, *, kind: str, prefix: str
    ) -> ManuscriptGenerationJob:
        key = f"{prefix}:{document.id}:{document.content_hash[:16]}"
        existing = self.db.scalar(
            select(ManuscriptGenerationJob).where(
                ManuscriptGenerationJob.manuscript_version_id == document.manuscript_version_id,
                ManuscriptGenerationJob.idempotency_key == key,
            )
        )
        if existing is not None:
            return existing
        job = ManuscriptGenerationJob(
            manuscript_id=document.manuscript_id,
            manuscript_version_id=document.manuscript_version_id,
            target_document_id=document.id,
            target_logical_version=document.logical_version,
            target_content_hash=document.content_hash,
            rendition_kind=kind,
            idempotency_key=key,
            status="PENDING",
            current_step="QUEUED",
            available_at=utc_now(),
            created_by=self.user.id,
        )
        self.db.add(job)
        self.db.flush()
        return job

    def _validate_main_source(
        self, document: ManuscriptDocument, content: ManuscriptContent | AnonymousContent
    ) -> None:
        source = self.db.scalar(
            select(ManuscriptFile)
            .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
            .where(
                ManuscriptFile.id == str(content.source_file_id),
                ManuscriptFile.manuscript_id == document.manuscript_id,
                ManuscriptFile.manuscript_version_id == document.manuscript_version_id,
                ManuscriptFile.deleted_at.is_(None),
                FileFamily.file_type == "main_manuscript",
                FileFamily.deleted_at.is_(None),
            )
        )
        if source is None:
            raise AppError(422, "INVALID_MANUSCRIPT_SOURCE", "主稿件源文件必须属于当前稿件版本")

    def update_content(
        self, document_id: str, payload: DocumentUpdateRequest
    ) -> ManuscriptDocumentResponse:
        document = self._get_document(document_id, lock=True, write=True)
        self._check_version(document, payload)
        content: DocumentContent = TypeAdapter(DocumentContent).validate_python(payload.content)
        if content.document_type.value != document.document_type:
            raise AppError(422, "DOCUMENT_TYPE_MISMATCH", "文档类型不能修改")
        if isinstance(content, (ManuscriptContent, AnonymousContent)):
            self._validate_main_source(document, content)
        values = content.model_dump(mode="json")
        issues = [issue.model_dump() for issue in validate_for_approval(content)]
        target = (
            self._new_child(document, values)
            if document.status == DocumentStatus.APPROVED.value
            else document
        )
        if target is document:
            for rendition in self.db.scalars(
                select(ManuscriptDocumentRendition).where(
                    ManuscriptDocumentRendition.document_id == document.id,
                    ManuscriptDocumentRendition.is_current.is_(True),
                )
            ).all():
                rendition.is_current = False
        target.content = values
        target.content_hash = content_hash(values)
        target.validation_issues = issues
        target.status = (
            DocumentStatus.DRAFT.value
            if target is not document
            else DocumentStatus.NEEDS_INPUT.value if issues else DocumentStatus.READY.value
        )
        generation = self._queue_document(target, kind="DRAFT", prefix="update")
        self.db.commit()
        return self._document_response(target).model_copy(
            update={"generation_job_id": UUID(generation.id)}
        )

    def regenerate(
        self, document_id: str, action: DocumentVersionAction
    ) -> ManuscriptGenerationJob:
        document = self._get_document(document_id, lock=True, write=True)
        self._check_version(document, action)
        child = self._new_child(document, document.content)
        job = self._queue_document(child, kind="DRAFT", prefix="regenerate")
        self.db.commit()
        return job

    def approve(
        self, document_id: str, action: DocumentVersionAction
    ) -> ManuscriptGenerationJob:
        document = self._get_document(document_id, lock=True, write=True)
        self._check_version(document, action)
        content: DocumentContent = TypeAdapter(DocumentContent).validate_python(document.content)
        issues = validate_for_approval(content)
        if issues:
            raise AppError(409, "DOCUMENT_NOT_READY", "文档仍有需要补充或确认的内容")
        job = self._queue_document(document, kind="FINAL", prefix="approve")
        document.status = DocumentStatus.READY.value
        self.db.commit()
        return job
