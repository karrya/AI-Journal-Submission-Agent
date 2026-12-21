"""Build confirmation summaries from actual review-page text."""

from __future__ import annotations

import hashlib
from copy import deepcopy

from app.automation.adapters import AdapterContractError


def _normalized(value: str) -> str:
    return " ".join(str(value).split()).casefold()


class SubmissionSummaryBuilder:
    def __init__(self, browser):
        self.browser = browser

    def _read_review(self, control_id: str, observation_id: str) -> dict:
        reader = getattr(self.browser, "review_material", None)
        if callable(reader):
            material = reader(control_id, observation_id)
            if isinstance(material, dict):
                return material
        return {
            "text": self.browser.text_control(control_id, observation_id),
            "authors": None,
            "files": None,
        }

    @staticmethod
    def _validate_cardinality(
        actual: list[str] | None,
        expected: list[str],
        *,
        ordered: bool,
        label: str,
    ) -> None:
        if actual is None:
            return
        normalized_actual = [_normalized(item) for item in actual]
        normalized_expected = [_normalized(item) for item in expected]
        if not ordered:
            normalized_actual.sort()
            normalized_expected.sort()
        if normalized_actual != normalized_expected:
            raise AdapterContractError(f"review {label} cardinality or values differ")

    def build(
        self, context, draft, review_control_id: str, observation_id: str
    ) -> dict:
        material = self._read_review(review_control_id, observation_id)
        review_text = str(material.get("text") or "")
        normalized_review = _normalized(review_text)
        if not normalized_review:
            raise AdapterContractError("review page has no readable content")

        title = context.metadata.get("title")
        if not isinstance(title, str) or not title.strip():
            raise AdapterContractError("frozen manuscript title is unavailable")
        expected_text = [title]
        for key in ("abstract", "article_type", "language"):
            value = context.metadata.get(key)
            if value is not None and str(value).strip():
                expected_text.append(str(value))
        keywords = context.metadata.get("keywords") or []
        if isinstance(keywords, list):
            expected_text.extend(str(item) for item in keywords if str(item).strip())
        author_names = [author.get("display_name", "") for author in context.authors]
        expected_text.extend(author_names)
        expected_text.extend(upload.filename for upload in context.files)
        if any(
            not isinstance(value, str)
            or not value.strip()
            or _normalized(value) not in normalized_review
            for value in expected_text
        ):
            raise AdapterContractError(
                "review page does not contain all frozen metadata, authors and filenames"
            )
        self._validate_cardinality(
            material.get("authors"), author_names, ordered=True, label="authors"
        )
        self._validate_cardinality(
            material.get("files"),
            [upload.filename for upload in context.files],
            ordered=False,
            label="files",
        )

        files = []
        for upload in context.files:
            if not upload.file_id:
                raise AdapterContractError("universal upload is missing a stable file ID")
            files.append(
                {
                    "file_id": upload.file_id,
                    "purpose": upload.purpose,
                    "filename": upload.filename,
                    "size_bytes": upload.path.stat().st_size
                    if upload.path.is_file()
                    else getattr(upload, "size_bytes", None),
                    "sha256": upload.sha256,
                }
            )
        return {
            "schema_version": 1,
            "journal_id": context.journal_id,
            "journal_name": context.journal_name,
            "portal_id": context.portal_id,
            "manuscript_version_id": context.manuscript_version_id,
            "account": context.login_name,
            "draft_id": draft.id,
            "draft_url": draft.url,
            "title": title,
            "article_type": context.metadata.get("article_type"),
            "abstract": context.metadata.get("abstract"),
            "keywords": deepcopy(keywords),
            "language": context.metadata.get("language"),
            "authors": deepcopy(list(context.authors)),
            "files": files,
            "declarations": deepcopy(dict(context.declarations)),
            "review_text_sha256": hashlib.sha256(
                normalized_review.encode("utf-8")
            ).hexdigest(),
            "review_excerpt": " ".join(review_text.split())[:4000],
            "review_authors": deepcopy(material.get("authors")),
            "review_files": deepcopy(material.get("files")),
        }
