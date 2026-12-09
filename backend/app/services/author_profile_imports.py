"""Validated, temporary DOC/DOCX parsing for author profile drafts."""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.errors import AppError
from app.schemas.authors import AuthorProfileImportResponse
from app.services.authors import DomainService
from app.services.document_extraction import DocumentExtractionError, parse_document
from app.services.file_validation import FileValidator
from app.services.author_profile_parser import parse_author_profile_text
from app.services.permissions import Permission


class AuthorProfileImportService(DomainService):
    def _authorize(self, author_id: str | None) -> None:
        if author_id is None:
            self._require_admin()
            return
        self._require_author(
            author_id,
            Permission.AUTHOR_PROFILE_UPDATE,
            Permission.AUTHOR_PROFILE_READ,
        )

    def parse_upload(
        self, upload: UploadFile, author_id: str | None
    ) -> AuthorProfileImportResponse:
        self._authorize(author_id)
        suffix = Path(upload.filename or "").suffix.lower()
        safe_suffix = suffix if suffix in {".doc", ".docx"} else ".invalid"
        with TemporaryDirectory(prefix="author-profile-import-") as temporary:
            path = Path(temporary) / f"source{safe_suffix}"
            validator = FileValidator(max_bytes=get_settings().max_upload_bytes)
            validator.store(upload.file, path)
            validated = validator.inspect(
                path, upload.filename or "", upload.content_type or ""
            )
            try:
                document = parse_document(path, validated.mime_type)
            except DocumentExtractionError:
                raise AppError(
                    422,
                    "AUTHOR_PROFILE_IMPORT_PARSE_FAILED",
                    "无法解析作者 Word 文档，请检查文件内容",
                ) from None
            return parse_author_profile_text(document.model_text)
