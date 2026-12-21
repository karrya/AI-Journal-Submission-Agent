"""Generate, render, and persist manuscript document renditions outside web requests."""

import hashlib
import shutil
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session
from pydantic import TypeAdapter

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import (
    Author,
    AuthorEmail,
    AuthorInstitution,
    FileFamily,
    Institution,
    Manuscript,
    ManuscriptAuthor,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptFile,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
    User,
    utc_now,
)
from app.schemas.manuscript_pipeline import (
    CreditAssignment,
    DocumentContent,
    DocumentStatus,
    DocumentType,
    MaterialDraftInput,
    MaterialDraftResult,
    ModelSection,
    PermissionEntry,
    Reviewer,
)
from app.services.audit import AuditService
from app.services.author_profile_values import preferred_affiliation
from app.services.document_extraction import parse_document, redact_credentials
from app.services.document_rendering import DocumentRenderer, RenderingError
from app.services.document_templates import (
    AuthorContext,
    DocumentContext,
    build_document,
    validate_for_approval,
)
from app.services.files import FileService
from app.services.generated_document_cleanup import prune_generated_document_group
from app.services.manuscript_documents import content_hash, document_file_type
from app.services.manuscript_model import ManuscriptModelClient, ManuscriptModelError
from app.services.storage import StorageService
from app.workers.worker_control import LeaseLost, WorkCancelled


def required_document_types(
    context: DocumentContext, imported_item_kinds: set[str]
) -> list[str]:
    """Select useful documents before drafting or rendering placeholder declarations."""
    manuscript = context.manuscript

    def has_text(value: str | None) -> bool:
        return bool(value and value.strip())

    selected = {
        DocumentType.MANUSCRIPT.value,
        DocumentType.TITLE_PAGE.value,
        DocumentType.ANONYMOUS.value,
        DocumentType.COVER_LETTER.value,
        DocumentType.DECLARATION.value,
        DocumentType.HIGHLIGHTS.value,
        DocumentType.GRAPHICAL_ABSTRACT.value,
    }
    if has_text(manuscript.conflict_of_interest_statement) or "CONFLICT_OF_INTEREST" in imported_item_kinds:
        selected.add(DocumentType.CONFLICT_OF_INTEREST.value)
    if (
        has_text(manuscript.author_contributions)
        or bool(context.credit_assignments)
        or "AUTHOR_CONTRIBUTION" in imported_item_kinds
    ):
        selected.add(DocumentType.AUTHOR_CONTRIBUTION.value)
    if (
        has_text(manuscript.ethics_statement)
        or context.ethics_not_applicable
        or {"ETHICS_STATEMENT", "ETHICS_EVIDENCE"}.intersection(imported_item_kinds)
    ):
        selected.add(DocumentType.ETHICS.value)
    if (
        has_text(context.permission_statement)
        or bool(context.permission_entries)
        or context.permission_not_applicable
        or {"PERMISSION", "PERMISSION_EVIDENCE"}.intersection(imported_item_kinds)
    ):
        selected.add(DocumentType.PERMISSION.value)
    return [document_type.value for document_type in DocumentType if document_type.value in selected]


class ManuscriptGenerationService:
    def __init__(
        self,
        db: Session,
        *,
        model: ManuscriptModelClient | None = None,
        renderer: DocumentRenderer | None = None,
        worker_id: str = "manuscript-worker",
    ):
        self.db = db
        self.model = model or ManuscriptModelClient()
        self.renderer = renderer or DocumentRenderer()
        self.worker_id = worker_id
        self.storage = StorageService()
        self.audit = AuditService(db)

    def _accepted_values(self, manuscript_id: str) -> dict:
        import_job = self.db.scalar(
            select(ManuscriptImportJob)
            .where(ManuscriptImportJob.manuscript_id == manuscript_id)
            .order_by(ManuscriptImportJob.created_at.desc())
            .limit(1)
        )
        if import_job is None:
            return {}
        candidates = self.db.scalars(
            select(ManuscriptMetadataCandidate).where(
                ManuscriptMetadataCandidate.job_id == import_job.id,
                ManuscriptMetadataCandidate.review_status.in_(["ACCEPTED", "EDITED"]),
            )
        ).all()
        return {candidate.field_path: candidate.value_json for candidate in candidates}

    def _accepted_item_kinds(self, manuscript_id: str) -> set[str]:
        import_job = self.db.scalar(
            select(ManuscriptImportJob)
            .where(ManuscriptImportJob.manuscript_id == manuscript_id)
            .order_by(ManuscriptImportJob.created_at.desc())
            .limit(1)
        )
        if import_job is None:
            return set()
        return set(self.db.scalars(
            select(ManuscriptImportItem.kind).where(
                ManuscriptImportItem.job_id == import_job.id,
                ManuscriptImportItem.review_status.in_(["ACCEPTED", "EDITED"]),
                ManuscriptImportItem.sensitive.is_(False),
            )
        ).all())

    def _main_file(self, manuscript: Manuscript, target: ManuscriptDocument | None) -> ManuscriptFile | None:
        if target is not None and target.document_type in {
            DocumentType.MANUSCRIPT.value,
            DocumentType.ANONYMOUS.value,
        }:
            source_id = target.content.get("source_file_id")
            if source_id and source_id != str(UUID(int=0)):
                record = self.db.scalar(
                    select(ManuscriptFile)
                    .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
                    .where(
                        ManuscriptFile.id == source_id,
                        ManuscriptFile.manuscript_id == target.manuscript_id,
                        ManuscriptFile.manuscript_version_id == target.manuscript_version_id,
                        ManuscriptFile.deleted_at.is_(None),
                        FileFamily.file_type == "main_manuscript",
                        FileFamily.deleted_at.is_(None),
                    )
                )
                if record is not None:
                    return record
        item = self.db.scalar(
            select(ManuscriptImportItem)
            .join(ManuscriptImportJob, ManuscriptImportJob.id == ManuscriptImportItem.job_id)
            .where(
                ManuscriptImportJob.manuscript_id == manuscript.id,
                ManuscriptImportItem.kind == "MAIN_MANUSCRIPT",
                ManuscriptImportItem.review_status.in_(["ACCEPTED", "EDITED"]),
                ManuscriptImportItem.source_file_id.is_not(None),
            )
            .order_by(ManuscriptImportItem.updated_at.desc())
        )
        return self.db.get(ManuscriptFile, item.source_file_id) if item else None

    def _source_path(self, record: ManuscriptFile | None) -> Path | None:
        if record is None:
            return None
        path = self.storage.resolve(record.storage_path)
        if self.storage.integrity(path, record.size_bytes, record.sha256) != "normal":
            raise RenderingError("source manuscript integrity check failed")
        return path

    def _context(self, job: ManuscriptGenerationJob) -> DocumentContext:
        manuscript = self.db.get(Manuscript, job.manuscript_id)
        if manuscript is None:
            raise RenderingError("manuscript is missing")
        values = self._accepted_values(manuscript.id)
        links = self.db.scalars(
            select(ManuscriptAuthor)
            .where(ManuscriptAuthor.manuscript_id == manuscript.id)
            .order_by(ManuscriptAuthor.position.asc())
        ).all()
        authors: list[AuthorContext] = []
        for link in links:
            author = self.db.get(Author, link.author_id)
            if author is None:
                continue
            email = self.db.scalar(
                select(AuthorEmail)
                .where(AuthorEmail.author_id == author.id, AuthorEmail.deleted_at.is_(None))
                .order_by(AuthorEmail.is_primary.desc(), AuthorEmail.created_at.asc())
            )
            affiliation = preferred_affiliation(author, manuscript.language)
            if not affiliation:
                affiliation = (
                    self.db.scalar(
                        select(Institution.name)
                        .join(
                            AuthorInstitution,
                            AuthorInstitution.institution_id == Institution.id,
                        )
                        .where(
                            AuthorInstitution.author_id == author.id,
                            AuthorInstitution.deleted_at.is_(None),
                            Institution.deleted_at.is_(None),
                        )
                        .order_by(
                            AuthorInstitution.is_current.desc(),
                            AuthorInstitution.display_order.asc(),
                            AuthorInstitution.created_at.asc(),
                        )
                        .limit(1)
                    )
                    or ""
                )
            authors.append(
                AuthorContext(
                    author_id=author.id,
                    display_name=author.display_name,
                    email=email.normalized_email if email else "",
                    affiliation=affiliation,
                    is_corresponding=link.is_corresponding,
                )
            )
        main = self._main_file(manuscript, None)
        return DocumentContext(
            manuscript=manuscript,
            authors=authors,
            source_file_id=main.id if main else None,
            target_journal=str(values.get("target_journal") or ""),
            editor=str(values.get("editor") or ""),
            reviewers=[
                Reviewer.model_validate(value) for value in values.get("reviewers", [])
            ],
            omit_reviewers=bool(values.get("omit_reviewers")),
            originality_confirmed=bool(values.get("originality_confirmed")),
            credit_assignments=[
                CreditAssignment.model_validate(value)
                for value in values.get("credit_assignments", [])
            ],
            credit_confirmed=bool(values.get("credit_confirmed")),
            ethics_not_applicable=bool(values.get("ethics_not_applicable")),
            ethics_evidence_file_ids=[
                UUID(value) for value in values.get("ethics_evidence_file_ids", [])
            ],
            permission_not_applicable=bool(values.get("permission_not_applicable")),
            permission_statement=values.get("permission_statement"),
            permission_entries=[
                PermissionEntry.model_validate(value)
                for value in values.get("permission_entries", [])
            ],
            graphical_image_id=(
                UUID(values["graphical_image_id"])
                if values.get("graphical_image_id")
                else None
            ),
            graphical_layout_confirmed=bool(values.get("graphical_layout_confirmed")),
        )

    def _draft(
        self,
        document_type: DocumentType,
        context: DocumentContext,
        source_path: Path | None,
    ) -> MaterialDraftResult | None:
        if document_type in {
            DocumentType.MANUSCRIPT,
            DocumentType.TITLE_PAGE,
            DocumentType.ANONYMOUS,
            DocumentType.DECLARATION,
            DocumentType.CONFLICT_OF_INTEREST,
            DocumentType.ETHICS,
            DocumentType.PERMISSION,
        }:
            return None
        parsed_sections: list[ModelSection] = []
        if source_path is not None:
            parsed = redact_credentials(parse_document(source_path, DOCX_MIME))
            source_text = parsed.model_text
            parsed_sections = [
                ModelSection(
                    heading=section.heading,
                    text=section.text,
                    anchor=(
                        f"page:{section.anchor.page}"
                        if section.anchor.page is not None
                        else f"p:{section.anchor.paragraph_start}"
                    ),
                )
                for section in parsed.document.sections
                if section.text.strip()
            ]
            anchors = [section.anchor for section in parsed_sections] or ["document"]
        else:
            source_text = f"{context.manuscript.title}\n{context.manuscript.abstract}"
            anchors = ["document"]
        if document_type == DocumentType.HIGHLIGHTS:
            if not parsed_sections:
                parsed_sections = [ModelSection(
                    heading="Manuscript", text=source_text, anchor="document"
                )]
                anchors = ["document"]
            source_text = "Use the supplied anchored manuscript sections as evidence."
        else:
            parsed_sections = []
        payload = MaterialDraftInput(
            document_type=document_type,
            source_text=source_text,
            metadata={
                "title": context.manuscript.title,
                "article_type": context.manuscript.article_type,
                "language": context.manuscript.language,
            },
            allowed_anchors=anchors,
            sections=parsed_sections,
        )
        try:
            return self.model.draft_material(payload)
        except ManuscriptModelError as exc:
            if exc.code == "MODEL_NOT_CONFIGURED":
                return None
            raise

    def _existing_rendition(
        self, document_id: str, format: str, kind: str
    ) -> ManuscriptDocumentRendition | None:
        return self.db.scalar(
            select(ManuscriptDocumentRendition).where(
                ManuscriptDocumentRendition.document_id == document_id,
                ManuscriptDocumentRendition.format == format,
                ManuscriptDocumentRendition.rendition_kind == kind,
            )
        )

    def _store_file(
        self,
        *,
        document: ManuscriptDocument,
        job: ManuscriptGenerationJob,
        user: User,
        source_path: Path,
        filename: str,
        declared_mime: str,
        format: str,
        kind: str,
        sha256: str,
    ) -> None:
        existing = self._existing_rendition(document.id, format, kind)
        if existing is not None:
            if existing.sha256 != sha256:
                raise RenderingError("existing rendition content differs")
            existing.is_current = True
            return
        for rendition in self.db.scalars(
            select(ManuscriptDocumentRendition).where(
                ManuscriptDocumentRendition.document_id == document.id,
                ManuscriptDocumentRendition.format == format,
            )
        ).all():
            rendition.is_current = False
        service = FileService(self.db, user, job.id)
        family = self.db.scalar(
            select(FileFamily)
            .where(
                FileFamily.manuscript_id == document.manuscript_id,
                FileFamily.file_type == document_file_type(DocumentType(document.document_type)),
                FileFamily.deleted_at.is_(None),
            )
            .order_by(FileFamily.created_at.asc(), FileFamily.id.asc())
            .limit(1)
        )
        record = service.register_staged_member(
            manuscript_id=document.manuscript_id,
            version_id=document.manuscript_version_id,
            source_path=source_path,
            filename=filename,
            declared_mime=declared_mime,
            file_type=document_file_type(DocumentType(document.document_type)),
            display_name=family.display_name if family is not None else filename,
            file_family_id=family.id if family is not None else None,
        )
        self.db.add(
            ManuscriptDocumentRendition(
                document_id=document.id,
                file_id=record.id,
                format=format,
                rendition_kind=kind,
                is_current=True,
                renderer_version="python-docx-1.2.0",
                sha256=sha256,
            )
        )
        self.db.flush()

    @staticmethod
    def _clear_transient_issues(document: ManuscriptDocument) -> None:
        document.validation_issues = [
            issue
            for issue in document.validation_issues
            if issue.get("code") not in {
                "RENDERING_FAILED",
                "DOCUMENT_GENERATION_FAILED",
                "MODEL_RATE_LIMIT",
                "MODEL_SERVER_ERROR",
                "MODEL_UNAVAILABLE",
            }
        ]

    def _validate_target(
        self, job: ManuscriptGenerationJob, document: ManuscriptDocument
    ) -> None:
        if job.target_document_id is None:
            return
        if (
            job.target_document_id != document.id
            or job.target_logical_version != document.logical_version
            or job.target_content_hash != document.content_hash
            or document.status == DocumentStatus.SUPERSEDED.value
        ):
            raise AppError(
                409,
                "DOCUMENT_VERSION_CONFLICT",
                "目标任务的内容或逻辑版本已变化",
            )
        if job.rendition_kind == "FINAL":
            content: DocumentContent = TypeAdapter(DocumentContent).validate_python(
                document.content
            )
            if validate_for_approval(content):
                raise AppError(
                    409,
                    "DOCUMENT_NOT_READY",
                    "目标任务仍有未确认的修改",
                )

    def _heartbeat(self, job_id: str) -> None:
        job = self.db.scalar(
            select(ManuscriptGenerationJob)
            .where(ManuscriptGenerationJob.id == job_id)
            .with_for_update()
        )
        if job is None or job.worker_id != self.worker_id:
            raise LeaseLost("generation lease is owned by another worker")
        if job.cancel_requested or job.status == "CANCELLED":
            raise WorkCancelled("generation cancelled")
        job.lease_expires_at = utc_now() + timedelta(minutes=5)
        self.db.commit()

    def _render_document(
        self,
        document: ManuscriptDocument,
        job: ManuscriptGenerationJob,
        context: DocumentContext,
    ) -> None:
        self._heartbeat(job.id)
        self._validate_target(job, document)
        kind = job.rendition_kind
        existing_docx = self._existing_rendition(document.id, "DOCX", kind)
        if existing_docx is not None:
            record = self.db.get(ManuscriptFile, existing_docx.file_id)
            if (
                record is not None
                and self.storage.integrity(
                    self.storage.resolve(record.storage_path), record.size_bytes, record.sha256
                ) == "normal"
            ):
                self._clear_transient_issues(document)
                if kind == "FINAL":
                    document.status = DocumentStatus.APPROVED.value
                    document.approved_by = job.created_by
                    document.approved_at = utc_now()
                obsolete_paths = prune_generated_document_group(
                    self.db,
                    self.storage,
                    manuscript_version_id=document.manuscript_version_id,
                    document_type=document.document_type,
                    keep_document_id=document.id,
                    apply=True,
                ).paths
                self.db.commit()
                for obsolete_path in obsolete_paths:
                    self.storage.remove(obsolete_path)
                return
        main_file = self._main_file(context.manuscript, document)
        source_path = self._source_path(main_file)
        kind = job.rendition_kind
        draft = kind == "DRAFT"
        settings = get_settings()
        root = Path(
            settings.manuscript_staging_root
            or Path(settings.storage_root) / "manuscript-staging"
        )
        destination = root / "generation" / job.id / document.id
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        assets: dict[str, Path] = {}
        if document.document_type == DocumentType.GRAPHICAL_ABSTRACT.value:
            figure_rows = self.db.execute(
                select(ManuscriptFile)
                .join(FileFamily, FileFamily.id == ManuscriptFile.file_family_id)
                .where(
                    ManuscriptFile.manuscript_id == document.manuscript_id,
                    ManuscriptFile.manuscript_version_id == document.manuscript_version_id,
                    FileFamily.file_type == "figure",
                )
            ).scalars().all()
            for record in figure_rows:
                path = self._source_path(record)
                if path is not None:
                    assets[record.id] = path
        rendered = self.renderer.render(
            document,
            source_path,
            destination,
            draft,
            assets=assets,
            include_pdf=False,
        )
        self._heartbeat(job.id)
        self.db.refresh(document)
        self._validate_target(job, document)
        user = self.db.get(User, job.created_by)
        if user is None:
            raise RenderingError("generation user is missing")
        self._store_file(
            document=document,
            job=job,
            user=user,
            source_path=rendered.docx_path,
            filename=rendered.docx_path.name,
            declared_mime=DOCX_MIME,
            format="DOCX",
            kind=kind,
            sha256=rendered.docx_sha256,
        )
        if rendered.pdf_path is not None and rendered.pdf_sha256 is not None:
            self._store_file(
                document=document,
                job=job,
                user=user,
                source_path=rendered.pdf_path,
                filename=rendered.pdf_path.name,
                declared_mime="application/pdf",
                format="PDF",
                kind=kind,
                sha256=rendered.pdf_sha256,
            )
        self._heartbeat(job.id)
        self._clear_transient_issues(document)
        if kind == "FINAL":
            document.status = DocumentStatus.APPROVED.value
            document.approved_by = user.id
            document.approved_at = utc_now()
        elif not document.validation_issues:
            document.status = DocumentStatus.READY.value
        obsolete_paths = prune_generated_document_group(
            self.db,
            self.storage,
            manuscript_version_id=document.manuscript_version_id,
            document_type=document.document_type,
            keep_document_id=document.id,
            apply=True,
        ).paths
        self.db.commit()
        for obsolete_path in obsolete_paths:
            self.storage.remove(obsolete_path)

    def _ensure_document(
        self,
        job: ManuscriptGenerationJob,
        document_type: DocumentType,
        context: DocumentContext,
        source_path: Path | None,
    ) -> ManuscriptDocument:
        existing = self.db.scalar(
            select(ManuscriptDocument)
            .where(
                ManuscriptDocument.manuscript_version_id == job.manuscript_version_id,
                ManuscriptDocument.document_type == document_type.value,
            )
            .order_by(ManuscriptDocument.logical_version.desc())
        )
        if existing is not None:
            return existing
        draft = self._draft(document_type, context, source_path)
        built = build_document(document_type, context, draft)
        content = built.content.model_dump(mode="json")
        main_file = self._main_file(context.manuscript, None)
        source_hash = (
            main_file.sha256
            if main_file is not None
            else hashlib.sha256(context.manuscript.id.encode()).hexdigest()
        )
        document = ManuscriptDocument(
            manuscript_id=job.manuscript_id,
            manuscript_version_id=job.manuscript_version_id,
            document_type=document_type.value,
            logical_version=1,
            content=content,
            content_hash=content_hash(content),
            template_version="generic-v1",
            source_hash=source_hash,
            status=built.status.value,
            validation_issues=[issue.model_dump() for issue in built.issues],
            created_by=job.created_by,
        )
        self.db.add(document)
        self.db.flush()
        return document

    def process(self, job_id: str) -> None:
        job = self.db.get(ManuscriptGenerationJob, job_id)
        if job is None:
            raise ValueError("generation job does not exist")
        if job.status in {"COMPLETED", "CANCELLED"} or job.cancel_requested:
            return
        if (
            job.status == "PROCESSING"
            and job.worker_id is not None
            and job.worker_id != self.worker_id
        ):
            return
        job.status = "PROCESSING"
        job.current_step = "FINALIZING" if job.rendition_kind == "FINAL" else "GENERATING"
        job.worker_id = self.worker_id
        job.lease_expires_at = utc_now() + timedelta(minutes=5)
        self.db.commit()
        failures = 0
        retryable = False
        last_code = None
        try:
            context = self._context(job)
            main_file = self._main_file(context.manuscript, None)
            source_path = self._source_path(main_file)
            if job.target_document_id is not None:
                target = self.db.get(ManuscriptDocument, job.target_document_id)
                if target is None:
                    raise RenderingError("target document is missing")
                documents = [target]
            else:
                documents = []
                required_types = set(required_document_types(
                    context, self._accepted_item_kinds(context.manuscript.id)
                ))
                for document_type in DocumentType:
                    if document_type.value not in required_types:
                        continue
                    job.current_step = f"DRAFTING_{document_type.value}"
                    self._heartbeat(job.id)
                    document = self._ensure_document(job, document_type, context, source_path)
                    self.db.commit()
                    documents.append(document)
            for index, document in enumerate(documents, 1):
                job.current_step = f"RENDERING_{document.document_type}"
                self._heartbeat(job.id)
                if job.cancel_requested:
                    job.status = "CANCELLED"
                    job.current_step = "CANCELLED"
                    job.completed_at = utc_now()
                    break
                try:
                    self._render_document(document, job, context)
                except (WorkCancelled, LeaseLost):
                    self.db.rollback()
                    raise
                except Exception as exc:
                    self.db.rollback()
                    failures += 1
                    if isinstance(exc, ManuscriptModelError):
                        retryable = retryable or exc.retryable
                        code = exc.code
                        message = str(exc)
                    elif isinstance(exc, AppError):
                        code = exc.code
                        message = str(exc)
                    elif isinstance(exc, RenderingError):
                        retryable = True
                        code = "RENDERING_FAILED"
                        message = str(exc)
                    else:
                        code = "DOCUMENT_GENERATION_FAILED"
                        message = "文档生成失败"
                    last_code = code
                    current = self.db.get(ManuscriptDocument, document.id)
                    if current is not None:
                        if current.status != DocumentStatus.SUPERSEDED.value:
                            current.status = DocumentStatus.NEEDS_INPUT.value
                            current.validation_issues = [
                                *current.validation_issues,
                                {"code": code, "message": message, "field_path": "", "blocking": True},
                            ]
                            self.db.commit()
                job.progress = int(index / len(documents) * 100)
                self.db.commit()
            if job.status != "CANCELLED":
                job.status = "FAILED" if failures else "COMPLETED"
                job.current_step = "PARTIAL_FAILURE" if failures else (
                    "COMPLETED" if job.rendition_kind == "FINAL" else "AWAITING_APPROVAL"
                )
                job.retryable = retryable
                job.last_error_code = last_code
                job.completed_at = utc_now() if not failures else None
            job.worker_id = None
            job.lease_expires_at = None
            self.audit.record(
                actor_user_id=None,
                actor_type="system",
                category="business",
                action="manuscript.document.generate",
                target_type="manuscript_generation_job",
                target_id=job.id,
                request_id=job.id,
                result="failure" if failures else "success",
                after={"status": job.status, "document_count": len(documents)},
                allowed_fields={"status", "document_count"},
            )
            self.db.commit()
        except LeaseLost:
            self.db.rollback()
            return
        except WorkCancelled:
            self.db.rollback()
            job = self.db.get(ManuscriptGenerationJob, job_id)
            if job is not None:
                job.status = "CANCELLED"
                job.current_step = "CANCELLED"
                job.worker_id = None
                job.lease_expires_at = None
                job.completed_at = utc_now()
                self.db.commit()
            return
        except Exception as exc:
            self.db.rollback()
            job = self.db.get(ManuscriptGenerationJob, job_id)
            if job is None:
                raise RuntimeError("generation job disappeared") from None
            job.status = "FAILED"
            job.current_step = "GENERATION_FAILED"
            if isinstance(exc, ManuscriptModelError):
                job.last_error_code = exc.code
                job.retryable = exc.retryable
            elif isinstance(exc, RenderingError):
                job.last_error_code = "RENDERING_FAILED"
                job.retryable = True
            else:
                job.last_error_code = "GENERATION_FAILED"
                job.retryable = False
            job.last_error_message = "文档生成任务失败"
            job.worker_id = None
            job.lease_expires_at = None
            self.db.commit()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
