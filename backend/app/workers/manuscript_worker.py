"""Leased manuscript archive analysis and generalized document classification."""

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import magic
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import (
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
    utc_now,
)
from app.schemas.manuscript_pipeline import (
    ClassificationInput,
    ImportItemKind,
    MetadataExtractionInput,
    ModelSection,
)
from app.services.archive_ingestion import ArchiveLimits, ArchiveSafetyError, extract_archive
from app.services.audit import AuditService
from app.services.document_extraction import (
    DocumentExtractionError,
    ParsedDocument,
    RedactionResult,
    SourceAnchor,
    compare_documents,
    parse_document,
    redact_credentials,
)
from app.services.manuscript_model import ManuscriptModelClient, ManuscriptModelError
from app.services.document_rendering import DocumentRenderer
from app.services.manuscript_generation import ManuscriptGenerationService
from app.workers.worker_control import LeaseLost, WorkCancelled

_ALLOWED_METADATA_FIELDS = [
    "title",
    "abstract",
    "keywords",
    "article_type",
    "subject_field",
    "language",
    "funding_statement",
    "funding_number",
    "funding_name",
    "publication_statement",
    "acknowledgements",
    "author_contributions",
    "clinical_trial_number",
    "conflict_of_interest_statement",
    "ethics_statement",
    "data_availability_statement",
    "authors",
    "author.display_name",
    "author.given_name",
    "author.family_name",
    "author.orcid",
    "author.email",
    "author.affiliation",
    "author.department",
    "author.position_title",
    "author.biography",
    "author.is_corresponding",
    "target_journal",
]
_METADATA_PATTERN = re.compile(
    r"作者|单位|作者简介|邮箱|author|affiliation|department|email|orcid|biography",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MainCandidateScore:
    item_id: str
    combined: float


@dataclass(frozen=True)
class MainSelection:
    selected: str | None
    requires_review: bool


def arbitrate_main_manuscript(scores: list[MainCandidateScore]) -> MainSelection:
    ordered = sorted(scores, key=lambda item: item.combined, reverse=True)
    if not ordered or ordered[0].combined < 0.85:
        return MainSelection(selected=None, requires_review=True)
    if len(ordered) > 1 and ordered[0].combined - ordered[1].combined < 0.15:
        return MainSelection(selected=None, requires_review=True)
    return MainSelection(selected=ordered[0].item_id, requires_review=False)


def _anchor_key(anchor: SourceAnchor) -> str:
    if anchor.page is not None:
        return f"page:{anchor.page}"
    if anchor.paragraph_start is not None:
        return f"p:{anchor.paragraph_start}"
    if anchor.table_index is not None:
        return f"table:{anchor.table_index}"
    return "document"


def _local_main_score(document: ParsedDocument) -> float:
    headings = {section.heading.casefold() for section in document.sections}
    text_length = len(document.model_text)
    score = 0.0
    if any(name.startswith("abstract") or name == "摘要" for name in headings):
        score += 0.25
    if any(name.startswith("keyword") or name == "关键词" for name in headings):
        score += 0.15
    if any(re.match(r"1\s|introduction|引言", name) for name in headings):
        score += 0.15
    if any(name.startswith("references") or name == "参考文献" for name in headings):
        score += 0.15
    if text_length >= 500:
        score += 0.15
    if text_length >= 1500:
        score += 0.15
    return min(score, 1.0)


def _looks_like_metadata(document: ParsedDocument) -> bool:
    return bool(_METADATA_PATTERN.search(document.model_text)) and _local_main_score(document) < 0.5


def _value_hash(value) -> str:
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(serialized.encode()).hexdigest()


class ManuscriptWorker:
    def __init__(
        self,
        db: Session,
        *,
        model: ManuscriptModelClient | None = None,
        worker_id: str = "manuscript-worker",
        archive_limits: ArchiveLimits | None = None,
        renderer: DocumentRenderer | None = None,
        generation: ManuscriptGenerationService | None = None,
    ):
        self.db = db
        self.model = model or ManuscriptModelClient()
        self.worker_id = worker_id
        self.archive_limits = archive_limits or ArchiveLimits()
        self.audit = AuditService(db)
        self.renderer = renderer or DocumentRenderer()
        self.generation = generation or ManuscriptGenerationService(
            db, model=self.model, renderer=self.renderer, worker_id=worker_id
        )

    def _item(
        self, job: ManuscriptImportJob, member
    ) -> ManuscriptImportItem:
        existing = self.db.scalar(
            select(ManuscriptImportItem).where(
                ManuscriptImportItem.job_id == job.id,
                ManuscriptImportItem.normalized_name_hash == member.normalized_name_hash,
            )
        )
        if existing is not None:
            return existing
        item = ManuscriptImportItem(
            job_id=job.id,
            member_name=member.display_name,
            normalized_name=member.normalized_name,
            normalized_name_hash=member.normalized_name_hash,
            display_name=Path(member.display_name).name[:255],
            sha256=member.sha256,
            mime_type=magic.from_file(str(member.source_path), mime=True),
            size_bytes=member.size_bytes,
            kind=ImportItemKind.UNKNOWN.value,
            parsed_summary={},
            parser_ref=str(member.source_path),
        )
        self.db.add(item)
        self.db.flush()
        return item

    def _candidate(
        self,
        job: ManuscriptImportJob,
        item: ManuscriptImportItem,
        *,
        field_path: str,
        value,
        anchor: str,
        confidence: float,
        safe_for_review: bool = False,
    ) -> None:
        if value is None or value == "":
            return
        value_hash = _value_hash(value)
        existing = self.db.scalar(
            select(ManuscriptMetadataCandidate).where(
                ManuscriptMetadataCandidate.item_id == item.id,
                ManuscriptMetadataCandidate.field_path == field_path,
                ManuscriptMetadataCandidate.value_hash == value_hash,
            )
        )
        if existing is not None:
            return
        self.db.add(
            ManuscriptMetadataCandidate(
                job_id=job.id,
                item_id=item.id,
                entity_type="author" if field_path.startswith("author") else "manuscript",
                field_path=field_path,
                value_json=value,
                original_value_json=value,
                value_hash=value_hash,
                source_anchor={"key": anchor},
                confidence=confidence,
                safe_for_review=safe_for_review,
            )
        )

    def _local_candidates(
        self,
        job: ManuscriptImportJob,
        item: ManuscriptImportItem,
        redacted: RedactionResult,
        anchors: list[str],
    ) -> None:
        document = redacted.document
        if document.title and "[REDACTED_" not in document.title and not _looks_like_metadata(document):
            self._candidate(
                job, item, field_path="title", value=document.title,
                anchor=anchors[0], confidence=0.92, safe_for_review=True,
            )
        for section in document.sections:
            normalized = section.heading.strip().casefold()
            anchor = _anchor_key(section.anchor)
            if normalized == "abstract" or normalized == "摘要":
                self._candidate(
                    job, item, field_path="abstract", value=section.text,
                    anchor=anchor, confidence=0.96, safe_for_review=True,
                )
            if normalized in {"keywords", "keyword", "关键词"}:
                keywords = [
                    value.strip()
                    for value in re.split(r"[;；,，]", section.text)
                    if value.strip()
                ]
                self._candidate(
                    job, item, field_path="keywords", value=keywords,
                    anchor=anchor, confidence=0.96, safe_for_review=True,
                )

    def _local_metadata_candidates(
        self,
        job: ManuscriptImportJob,
        item: ManuscriptImportItem,
        redacted: RedactionResult,
        anchors: list[str],
    ) -> None:
        lines = [line.strip() for line in redacted.model_text.splitlines() if line.strip()]
        take_biography = False

        def add(field: str, value: str | list[str], line: str, confidence: float = 0.9) -> None:
            source = next(
                (
                    section
                    for section in redacted.document.sections
                    if line and line in section.text
                ),
                None,
            )
            anchor = _anchor_key(source.anchor) if source else anchors[0]
            self._candidate(
                job, item, field_path=field, value=value, anchor=anchor, confidence=confidence,
                safe_for_review=True,
            )

        for index, line in enumerate(lines):
            labeled = re.match(
                r"^(选题|稿件标题|title|期刊|journal|单位|单位名称|affiliation|作者|author|作者简介|author biography|biography)\s*[:：]\s*(.*)$",
                line,
                re.IGNORECASE,
            )
            if labeled:
                label = labeled.group(1).casefold()
                value = labeled.group(2).strip()
                field = {
                    "选题": "title", "稿件标题": "title", "title": "title",
                    "期刊": "target_journal", "journal": "target_journal",
                    "单位": "author.affiliation", "单位名称": "author.affiliation",
                    "affiliation": "author.affiliation",
                    "作者": "author.display_name", "author": "author.display_name",
                }.get(label)
                if field and value:
                    add(field, value, line)
                if label in {"作者简介", "author biography", "biography"}:
                    take_biography = True
                    if value:
                        add("author.biography", value, line)
                        take_biography = False
            if take_biography and not labeled and index > 0:
                add("author.biography", line, line)
                take_biography = False
            orcid = re.search(r"\b(?:\d{4}-){3}\d{3}[\dXx]\b", line)
            if orcid:
                add("author.orcid", orcid.group(0).upper(), line, 0.99)
            email = re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", line, re.IGNORECASE)
            if email:
                add("author.email", email.group(0), line, 0.99)
            if re.fullmatch(r"[一-鿿]{2,4}", line) and not labeled:
                add("author.display_name", line, line, 0.82)
            elif (
                not labeled
                and re.fullmatch(r"[A-Za-z]+(?:[ .-][A-Za-z]+)+", line)
                and not re.search(r"University|College|Institute", line, re.IGNORECASE)
            ):
                add("author.alternate_names", [line], line, 0.8)
            if not labeled and re.search(r"大学|学院|University|College|Institute", line, re.IGNORECASE):
                add("author.affiliation", line, line, 0.84)

    def _model_analysis(
        self,
        job: ManuscriptImportJob,
        item: ManuscriptImportItem,
        redacted: RedactionResult,
    ) -> tuple[ImportItemKind, float, list[str]]:
        document = redacted.document
        anchors = [_anchor_key(section.anchor) for section in document.sections] or ["document"]
        if redacted.findings or not document.model_text.strip():
            return ImportItemKind.UNKNOWN, 0.0, anchors
        classification = self.model.classify(
            ClassificationInput(
                document_id=item.id,
                text=document.model_text,
                allowed_anchors=anchors,
            )
        )
        sections = [
            ModelSection(
                heading=section.heading,
                text=section.text,
                anchor=_anchor_key(section.anchor),
            )
            for section in document.sections
        ]
        if not sections:
            sections = [ModelSection(heading="Document", text=document.model_text, anchor=anchors[0])]
        metadata = self.model.extract_metadata(
            MetadataExtractionInput(
                document_id=item.id,
                sections=sections,
                allowed_anchors=anchors,
                allowed_fields=_ALLOWED_METADATA_FIELDS,
            )
        )
        for candidate in metadata.candidates:
            self._candidate(
                job,
                item,
                field_path=candidate.field_path,
                value=candidate.value,
                anchor=candidate.source_anchor,
                confidence=candidate.confidence,
            )
        return classification.kind, classification.confidence, anchors

    def _heartbeat_import(self, job_id: str) -> None:
        job = self.db.scalar(
            select(ManuscriptImportJob)
            .where(ManuscriptImportJob.id == job_id)
            .with_for_update()
        )
        if job is None or job.worker_id != self.worker_id:
            raise LeaseLost("import lease is owned by another worker")
        if job.cancel_requested or job.status == "CANCELLED":
            raise WorkCancelled("import cancelled")
        job.lease_expires_at = utc_now() + timedelta(minutes=5)
        self.db.commit()

    def process_import(self, job_id: str) -> None:
        job = self.db.get(ManuscriptImportJob, job_id)
        if job is None:
            raise ValueError("import job does not exist")
        if job.status in {"AWAITING_REVIEW", "COMPLETED", "CANCELLED"} or job.cancel_requested:
            return
        if job.status != "PROCESSING":
            job.attempt_count += 1
        job.status = "PROCESSING"
        job.current_step = "EXTRACTING"
        job.progress = 5
        job.worker_id = self.worker_id
        job.lease_expires_at = utc_now() + timedelta(minutes=5)
        job.retryable = False
        self.db.commit()
        try:
            root = Path(job.staging_ref)
            extracted = root / "extracted"
            if extracted.exists():
                shutil.rmtree(extracted)
            result = extract_archive(
                root / "source.archive", extracted, self.archive_limits
            )
            parsed_documents: dict[str, ParsedDocument] = {}
            main_scores: list[MainCandidateScore] = []
            self.db.refresh(job)
            job.current_step = "ANALYZING"
            job.progress = 20
            for index, member in enumerate(result.members, 1):
                self._heartbeat_import(job.id)
                item = self._item(job, member)
                item.review_status = "PENDING"
                try:
                    parsed = parse_document(member.source_path, item.mime_type)
                except DocumentExtractionError:
                    item.parsed_summary = {"parse_status": "UNSUPPORTED_OR_UNREADABLE"}
                    continue
                redacted = redact_credentials(parsed)
                parsed_documents[item.id] = redacted.document
                item.parsed_summary = {
                    "title": redacted.document.title,
                    "table_count": parsed.table_count,
                    "image_count": parsed.image_count,
                    "equation_count": parsed.equation_count,
                    "needs_ocr": parsed.needs_ocr,
                    "credential_findings": len(redacted.findings),
                }
                anchors = [_anchor_key(section.anchor) for section in redacted.document.sections] or ["document"]
                self._local_candidates(job, item, redacted, anchors)
                if redacted.findings or _looks_like_metadata(redacted.document):
                    self._local_metadata_candidates(job, item, redacted, anchors)
                if redacted.findings:
                    item.sensitive = True
                    item.kind = ImportItemKind.SENSITIVE_CREDENTIAL.value
                    continue
                kind, model_score, anchors = self._model_analysis(job, item, redacted)
                local_score = _local_main_score(redacted.document)
                if local_score > 0 or kind == ImportItemKind.MAIN_MANUSCRIPT:
                    main_scores.append(
                        MainCandidateScore(item.id, (local_score + model_score) / 2)
                    )
                if kind == ImportItemKind.MAIN_MANUSCRIPT:
                    item.kind = ImportItemKind.MAIN_MANUSCRIPT.value
                elif _looks_like_metadata(redacted.document):
                    item.kind = ImportItemKind.AUTHOR_METADATA.value
                elif kind != ImportItemKind.UNKNOWN:
                    item.kind = kind.value
                item.confidence = max(local_score, model_score)
                job.progress = 20 + int(index / max(len(result.members), 1) * 60)
                self.db.commit()

            for left_id, left in parsed_documents.items():
                for right_id, right in parsed_documents.items():
                    if left_id >= right_id:
                        continue
                    if compare_documents(left, right).is_duplicate:
                        left_item = self.db.get(ManuscriptImportItem, left_id)
                        right_item = self.db.get(ManuscriptImportItem, right_id)
                        if left_item is None or right_item is None:
                            raise RuntimeError("persisted duplicate member is missing")
                        group = left_item.duplicate_group or right_item.duplicate_group or str(uuid4())
                        left_item.duplicate_group = group
                        right_item.duplicate_group = group

            deduplicated_scores: list[MainCandidateScore] = []
            self._heartbeat_import(job.id)
            score_positions: dict[str, int] = {}
            for score in main_scores:
                candidate = self.db.get(ManuscriptImportItem, score.item_id)
                if candidate is None:
                    raise RuntimeError("persisted main candidate is missing")
                key = f"group:{candidate.duplicate_group}" if candidate.duplicate_group else f"item:{candidate.id}"
                if key not in score_positions:
                    score_positions[key] = len(deduplicated_scores)
                    deduplicated_scores.append(score)
                elif candidate.mime_type.endswith("wordprocessingml.document"):
                    deduplicated_scores[score_positions[key]] = score

            selection = arbitrate_main_manuscript(deduplicated_scores)
            for score in main_scores:
                candidate = self.db.get(ManuscriptImportItem, score.item_id)
                if candidate is None:
                    raise RuntimeError("persisted main candidate is missing")
                if (
                    score.item_id != selection.selected
                    and candidate.kind == ImportItemKind.MAIN_MANUSCRIPT.value
                ):
                    candidate.kind = (
                        ImportItemKind.AUTHOR_METADATA.value
                        if _looks_like_metadata(parsed_documents[score.item_id])
                        else ImportItemKind.UNKNOWN.value
                    )
            if selection.selected is not None:
                selected = self.db.get(ManuscriptImportItem, selection.selected)
                if selected is None:
                    raise RuntimeError("selected main manuscript is missing")
                selected.kind = ImportItemKind.MAIN_MANUSCRIPT.value
            self.db.refresh(job)
            job.status = "AWAITING_REVIEW"
            job.current_step = "REVIEW_REQUIRED"
            job.progress = 100
            job.worker_id = None
            job.lease_expires_at = None
            job.review_summary = {
                "requires_main_selection": selection.requires_review,
                "item_count": len(result.members),
                "sensitive_count": sum(item.sensitive for item in self.db.scalars(
                    select(ManuscriptImportItem).where(ManuscriptImportItem.job_id == job.id)
                ).all()),
            }
            self.audit.record(
                actor_user_id=None,
                actor_type="system",
                category="business",
                action="manuscript.import.analyze",
                target_type="manuscript_import_job",
                target_id=job.id,
                author_id=job.owner_author_id,
                request_id=job.id,
                result="success",
                after={
                    "status": job.status,
                    "item_count": job.review_summary["item_count"],
                },
                allowed_fields={"status", "item_count"},
            )
            self.db.commit()
        except LeaseLost:
            self.db.rollback()
            return
        except WorkCancelled:
            self.db.rollback()
            job = self.db.get(ManuscriptImportJob, job_id)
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
            job = self.db.get(ManuscriptImportJob, job_id)
            if job is None:
                raise RuntimeError("import job disappeared during processing")
            if isinstance(exc, ManuscriptModelError):
                code = exc.code
                retryable = exc.retryable
                message = str(exc)
            elif isinstance(exc, ArchiveSafetyError):
                code = "ARCHIVE_UNSAFE"
                retryable = False
                message = "压缩包未通过安全检查"
            else:
                code = "IMPORT_ANALYSIS_FAILED"
                retryable = False
                message = "稿件分析失败"
            job.status = "FAILED"
            job.current_step = "ANALYSIS_FAILED"
            job.last_error_code = code
            job.last_error_message = message
            job.retryable = retryable
            job.worker_id = None
            job.lease_expires_at = None
            job.available_at = utc_now() + timedelta(seconds=min(60, 2 ** job.attempt_count))
            self.db.commit()

    def _claim_next_import(self) -> bool:
        now = utc_now()
        statement = (
            select(ManuscriptImportJob)
            .where(
                or_(ManuscriptImportJob.available_at.is_(None), ManuscriptImportJob.available_at <= now),
                ManuscriptImportJob.attempt_count < ManuscriptImportJob.max_attempts,
                or_(
                    ManuscriptImportJob.status == "PENDING",
                    and_(ManuscriptImportJob.status == "FAILED", ManuscriptImportJob.retryable.is_(True)),
                    and_(
                        ManuscriptImportJob.status == "PROCESSING",
                        ManuscriptImportJob.lease_expires_at < now,
                    ),
                ),
            )
            .order_by(ManuscriptImportJob.created_at.asc(), ManuscriptImportJob.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        job = self.db.scalar(statement)
        if job is None:
            self.db.rollback()
            return False
        job.status = "PROCESSING"
        job.current_step = "ANALYZING"
        job.attempt_count += 1
        job.worker_id = self.worker_id
        job.lease_expires_at = now + timedelta(minutes=5)
        self.db.commit()
        self.process_import(job.id)
        return True

    def claim_next(self) -> bool:
        if self._claim_next_import():
            return True
        return self._claim_next_generation()

    def _claim_next_generation(self) -> bool:
        now = utc_now()
        statement = (
            select(ManuscriptGenerationJob)
            .where(
                or_(
                    ManuscriptGenerationJob.available_at.is_(None),
                    ManuscriptGenerationJob.available_at <= now,
                ),
                ManuscriptGenerationJob.attempt_count < ManuscriptGenerationJob.max_attempts,
                or_(
                    ManuscriptGenerationJob.status == "PENDING",
                    and_(
                        ManuscriptGenerationJob.status == "FAILED",
                        ManuscriptGenerationJob.retryable.is_(True),
                    ),
                    and_(
                        ManuscriptGenerationJob.status == "PROCESSING",
                        ManuscriptGenerationJob.lease_expires_at < now,
                    ),
                ),
            )
            .order_by(ManuscriptGenerationJob.created_at.asc(), ManuscriptGenerationJob.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        job = self.db.scalar(statement)
        if job is None:
            self.db.rollback()
            return False
        job.status = "PROCESSING"
        job.current_step = "GENERATING"
        job.attempt_count += 1
        job.worker_id = self.worker_id
        job.lease_expires_at = now + timedelta(minutes=5)
        self.db.commit()
        self.generation.process(job.id)
        return True
