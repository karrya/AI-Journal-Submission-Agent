"""Deduplicate generated documents without touching original uploaded files."""

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import (
    FileFamily,
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptFile,
    ManuscriptGenerationJob,
)
from app.services.storage import StorageService


@dataclass
class CleanupResult:
    documents: int = 0
    renditions: int = 0
    generation_jobs: int = 0
    files: int = 0
    families: int = 0
    paths: list[Path] = field(default_factory=list)

    def add(self, other: "CleanupResult") -> None:
        self.documents += other.documents
        self.renditions += other.renditions
        self.generation_jobs += other.generation_jobs
        self.files += other.files
        self.families += other.families
        self.paths.extend(other.paths)


def prune_generated_document_group(
    db: Session,
    storage: StorageService,
    *,
    manuscript_version_id: str,
    document_type: str,
    keep_document_id: str | None = None,
    apply: bool,
) -> CleanupResult:
    result = CleanupResult()
    documents = db.scalars(
        select(ManuscriptDocument)
        .where(
            ManuscriptDocument.manuscript_version_id == manuscript_version_id,
            ManuscriptDocument.document_type == document_type,
        )
        .order_by(
            ManuscriptDocument.logical_version.desc(),
            ManuscriptDocument.created_at.desc(),
            ManuscriptDocument.id.desc(),
        )
    ).all()
    if not documents:
        return result
    document_ids = [document.id for document in documents]
    renditions = db.scalars(
        select(ManuscriptDocumentRendition)
        .where(ManuscriptDocumentRendition.document_id.in_(document_ids))
        .order_by(
            ManuscriptDocumentRendition.created_at.desc(),
            ManuscriptDocumentRendition.id.desc(),
        )
    ).all()
    if not renditions:
        return result

    keep_document = next(
        (document for document in documents if document.id == keep_document_id),
        None,
    )
    if keep_document is None:
        keep_document = next(
            (
                document
                for document in documents
                if any(
                    rendition.document_id == document.id and rendition.format == "DOCX"
                    for rendition in renditions
                )
            ),
            None,
        )
    if keep_document is None:
        return result
    keep_rendition = next(
        (
            rendition
            for rendition in renditions
            if rendition.document_id == keep_document.id and rendition.format == "DOCX"
        ),
        None,
    )
    if keep_rendition is None:
        keep_rendition = next(
            rendition for rendition in renditions if rendition.document_id == keep_document.id
        )

    obsolete_document_ids = [
        document.id for document in documents if document.id != keep_document.id
    ]
    obsolete_renditions = [
        rendition for rendition in renditions if rendition.id != keep_rendition.id
    ]
    obsolete_file_ids = {rendition.file_id for rendition in obsolete_renditions}
    active_job = None
    if obsolete_document_ids:
        active_job = db.scalar(
            select(ManuscriptGenerationJob.id).where(
                ManuscriptGenerationJob.target_document_id.in_(obsolete_document_ids),
                ManuscriptGenerationJob.status.in_(["PENDING", "PROCESSING"]),
            ).limit(1)
        )
    if active_job is not None:
        raise AppError(
            409,
            "GENERATION_ACTIVE",
            "存在进行中的文档生成任务，请先取消后再清理重复文档",
        )

    jobs: list[ManuscriptGenerationJob] = []
    if obsolete_document_ids:
        jobs = list(db.scalars(
            select(ManuscriptGenerationJob).where(
                ManuscriptGenerationJob.target_document_id.in_(obsolete_document_ids)
            )
        ).all())
    files = db.scalars(
        select(ManuscriptFile).where(ManuscriptFile.id.in_(obsolete_file_ids))
    ).all() if obsolete_file_ids else []
    result.documents = len(obsolete_document_ids)
    result.renditions = len(obsolete_renditions)
    result.generation_jobs = len(jobs)
    result.files = len(files)
    result.paths = [storage.resolve(record.storage_path) for record in files]
    empty_family_ids = []
    for family_id in {record.file_family_id for record in files}:
        remaining = db.scalar(
            select(ManuscriptFile.id).where(
                ManuscriptFile.file_family_id == family_id,
                ManuscriptFile.id.notin_(obsolete_file_ids),
            ).limit(1)
        )
        if remaining is None:
            empty_family_ids.append(family_id)
    result.families = len(empty_family_ids)
    if not apply:
        return result

    if obsolete_renditions:
        db.execute(
            delete(ManuscriptDocumentRendition).where(
                ManuscriptDocumentRendition.id.in_(
                    [rendition.id for rendition in obsolete_renditions]
                )
            )
        )
    if obsolete_document_ids:
        db.execute(
            delete(ManuscriptGenerationJob).where(
                ManuscriptGenerationJob.target_document_id.in_(obsolete_document_ids)
            )
        )
    db.execute(
        update(ManuscriptDocument)
        .where(ManuscriptDocument.id.in_(document_ids))
        .values(parent_id=None)
    )
    keep_rendition.is_current = True
    if obsolete_document_ids:
        db.execute(
            delete(ManuscriptDocument).where(
                ManuscriptDocument.id.in_(obsolete_document_ids)
            )
        )
    if obsolete_file_ids:
        db.execute(delete(ManuscriptFile).where(ManuscriptFile.id.in_(obsolete_file_ids)))
    for family_id in empty_family_ids:
        db.execute(delete(FileFamily).where(FileFamily.id == family_id))
    db.flush()
    return result


def cleanup_generated_documents(
    db: Session, storage: StorageService, *, apply: bool = False
) -> CleanupResult:
    result = CleanupResult()
    groups = db.execute(
        select(
            ManuscriptDocument.manuscript_version_id,
            ManuscriptDocument.document_type,
        )
        .join(
            ManuscriptDocumentRendition,
            ManuscriptDocumentRendition.document_id == ManuscriptDocument.id,
        )
        .distinct()
    ).all()
    for version_id, document_type in groups:
        result.add(prune_generated_document_group(
            db,
            storage,
            manuscript_version_id=version_id,
            document_type=document_type,
            apply=apply,
        ))
    return result
