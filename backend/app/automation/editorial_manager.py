"""Fail-closed Editorial Manager preparation, upload, and receipt adapter."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import quote, urlsplit

from app.automation.adapters import (
    AdapterAuthenticationError,
    AdapterContext,
    AdapterContractError,
    AdapterExecutionError,
    EvidenceInput,
    FrozenUpload,
    PreparationResult,
    SubmissionReceipt,
)
from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager_config import EditorialManagerAdapterConfig
from app.automation.network_policy import BrowserSecurityError


_DRAFT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_METADATA_FIELDS = ("article_type", "title", "abstract", "keywords", "language")


class EditorialManagerAdapter:
    def __init__(
        self,
        browser: AutomationBrowser,
        *,
        config: EditorialManagerAdapterConfig,
        owns_browser: bool = False,
    ):
        self.browser = browser
        self.config = config
        self._owns_browser = owns_browser

    def close(self) -> None:
        if self._owns_browser:
            self._owns_browser = False
            self.browser.__exit__(None, None, None)

    @staticmethod
    def _contract_error() -> AdapterContractError:
        return AdapterContractError(
            "Editorial Manager page or material contract does not match",
            retryable=False,
        )

    def _url(self, context: AdapterContext, path: str) -> str:
        parsed = urlsplit(context.portal_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise self._contract_error()
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def _draft_url_path(self, template: str, draft_id: str) -> str:
        return template.format(draft_id=quote(draft_id, safe=""))

    def _assert_current_url(self, context: AdapterContext, expected_path: str) -> None:
        # AutomationBrowser deliberately exposes no page evaluation; only read its URL.
        page = getattr(self.browser, "_page", None)
        current_url = getattr(page, "url", None)
        if not isinstance(current_url, str):
            raise self._contract_error()
        expected = urlsplit(self._url(context, expected_path))
        actual = urlsplit(current_url)
        expected_port = expected.port or (443 if expected.scheme == "https" else 80)
        actual_port = actual.port or (443 if actual.scheme == "https" else 80)
        if (
            actual.scheme != expected.scheme
            or actual.hostname != expected.hostname
            or actual_port != expected_port
            or actual.path != expected.path
            or actual.query != expected.query
            or actual.fragment != expected.fragment
            or actual.username is not None
            or actual.password is not None
        ):
            raise self._contract_error()

    def _selector(self, key: str, **values: Any) -> str:
        try:
            return self.config.selectors[key].format(**values)
        except (KeyError, ValueError):
            raise self._contract_error() from None

    @staticmethod
    def _json(value: str, expected_type: type) -> Any:
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            raise EditorialManagerAdapter._contract_error() from None
        if not isinstance(parsed, expected_type):
            raise EditorialManagerAdapter._contract_error()
        return parsed

    def _assert_edit_page(self, context: AdapterContext) -> None:
        if self.browser.text(self._selector("account")) != context.login_name:
            raise self._contract_error()
        if self.browser.text(self._selector("dom_version")) != self.config.dom_version:
            raise self._contract_error()
        required = self._json(self.browser.text(self._selector("required_fields")), list)
        expected = {
            *_METADATA_FIELDS,
            "authors",
            "declarations",
            *(item.purpose for item in context.files),
        }
        if (
            not all(isinstance(item, str) for item in required)
            or set(required) != expected
            or len(required) != len(expected)
        ):
            raise self._contract_error()

    def _restore_session(self, context: AdapterContext) -> bool:
        if context.session_state is None:
            return False
        self.browser.restore_session(context.session_state)
        try:
            self.browser.goto(self._url(context, self.config.new_submission_path))
            self._assert_current_url(context, self.config.new_submission_path)
            self._assert_edit_page(context)
            return True
        except BrowserSecurityError:
            raise
        except Exception:
            # Invalid or revoked sessions fall back to explicit credential login.
            self.browser.restore_session({})
            return False

    def _login_error_code(self) -> str | None:
        selector = self.config.selectors.get("login_error")
        if not selector:
            return None
        try:
            value = self.browser.text(selector).strip()
        except Exception:
            return None
        if not value:
            return None
        if (
            self.config.account_not_found_value is not None
            and value == self.config.account_not_found_value
        ):
            return "ACCOUNT_NOT_REGISTERED"
        if (
            self.config.invalid_credential_value is not None
            and value == self.config.invalid_credential_value
        ):
            return "ACCOUNT_LOGIN_FAILED"
        return None

    def _login(self, context: AdapterContext) -> None:
        if self._restore_session(context):
            return
        self.browser.goto(self._url(context, self.config.login_path))
        self._assert_current_url(context, self.config.login_path)
        self.browser.fill(self._selector("username"), context.login_name)
        self.browser.fill(self._selector("password"), context.secret)
        self.browser.click(self._selector("login"))
        try:
            self._assert_current_url(context, self.config.new_submission_path)
        except AdapterExecutionError as exc:
            code = self._login_error_code()
            if code is None:
                raise exc
            raise AdapterAuthenticationError(
                "Editorial Manager account authentication failed",
                code=code,
            ) from None
        self.browser.goto(self._url(context, self.config.new_submission_path))
        self._assert_current_url(context, self.config.new_submission_path)
        self._assert_edit_page(context)

    def _start_draft(self, context: AdapterContext) -> str:
        self._assert_current_url(context, self.config.new_submission_path)
        self._assert_edit_page(context)
        draft_id = self.browser.text(self._selector("draft_id")).strip()
        if not _DRAFT_ID.fullmatch(draft_id):
            raise self._contract_error()
        return draft_id

    def _fill_metadata(self, context: AdapterContext) -> None:
        metadata = context.metadata
        for name in _METADATA_FIELDS:
            if name not in metadata:
                raise self._contract_error()
        keywords = metadata["keywords"]
        if not isinstance(keywords, list) or not all(
            isinstance(item, str) for item in keywords
        ):
            raise self._contract_error()
        for name in _METADATA_FIELDS:
            value = json.dumps(keywords, ensure_ascii=False) if name == "keywords" else metadata[name]
            if not isinstance(value, str) or not value:
                raise self._contract_error()
            self.browser.fill(self._selector(name), value)
        self.browser.click(self._selector("save_metadata"))
        self._assert_current_url(context, self.config.new_submission_path)

    def _validate_author_gender(self, context: AdapterContext) -> None:
        if "author_gender" not in self.config.selectors:
            return
        for author in context.authors:
            if author.get("gender") not in {"male", "female", "other"}:
                raise self._contract_error()

    def _fill_authors(self, context: AdapterContext) -> None:
        authors = context.authors
        if not authors:
            raise self._contract_error()
        self._validate_author_gender(context)
        include_gender = "author_gender" in self.config.selectors
        for position, author in enumerate(authors, start=1):
            if (
                author.get("position") != position
                or not isinstance(author.get("display_name"), str)
                or not author["display_name"]
                or not isinstance(author.get("is_corresponding"), bool)
            ):
                raise self._contract_error()
            self.browser.fill(
                self._selector("author_name", position=position),
                author["display_name"],
            )
            self.browser.fill(
                self._selector("author_corresponding", position=position),
                str(author["is_corresponding"]).lower(),
            )
            if include_gender:
                value = self.config.author_gender_values[author["gender"]]
                if self.config.author_gender_control == "select":
                    self.browser.select_option(
                        self._selector("author_gender", position=position), value
                    )
                else:
                    self.browser.fill(
                        self._selector("author_gender", position=position), value
                    )
        self.browser.click(self._selector("save_authors"))
        self._assert_current_url(context, self.config.new_submission_path)

    def _confirm_declarations(self, context: AdapterContext) -> None:
        declarations = context.declarations
        required = self.config.required_declarations
        if set(declarations) != set(required) or any(
            declarations.get(name) is not True for name in required
        ):
            raise self._contract_error()
        for name in required:
            self.browser.fill(self._selector("declaration", name=name), "true")
        self.browser.click(self._selector("save_declarations"))
        self._assert_current_url(context, self.config.new_submission_path)

    def _verify_local_upload(self, upload: FrozenUpload) -> int:
        try:
            if upload.path.name != upload.filename or not upload.path.is_file():
                raise self._contract_error()
            content = upload.path.read_bytes()
        except OSError:
            raise self._contract_error() from None
        if hashlib.sha256(content).hexdigest() != upload.sha256:
            raise self._contract_error()
        return len(content)

    def _upload_and_verify(self, context: AdapterContext, *, draft_id: str) -> None:
        if not context.files or len({item.purpose for item in context.files}) != len(
            context.files
        ):
            raise self._contract_error()
        for index, upload in enumerate(context.files):
            if f"upload:{upload.purpose}" not in self.config.selectors:
                raise self._contract_error()
            self._verify_local_upload(upload)
            if index:
                self.browser.goto(self._url(context, self.config.new_submission_path))
                self._assert_current_url(context, self.config.new_submission_path)
                self._assert_edit_page(context)
            self.browser.set_input_files(
                self._selector(f"upload:{upload.purpose}"), upload.path
            )
            self.browser.click(self._selector("upload"))
            self._assert_current_url(
                context, self._draft_url_path(self.config.draft_path, draft_id)
            )

    def _expected_authors(self, context: AdapterContext) -> list[dict[str, Any]]:
        include_gender = "author_gender" in self.config.selectors
        return [
            {
                "display_name": author["display_name"],
                "position": position,
                "is_corresponding": author["is_corresponding"],
                **(
                    {"gender": self.config.author_gender_values[author["gender"]]}
                    if include_gender
                    else {}
                ),
            }
            for position, author in enumerate(context.authors, start=1)
        ]

    def _read_review_summary(
        self, context: AdapterContext, *, draft_id: str
    ) -> dict[str, Any]:
        self._assert_current_url(
            context, self._draft_url_path(self.config.draft_path, draft_id)
        )
        if self.browser.text(self._selector("draft_id")).strip() != draft_id:
            raise self._contract_error()
        metadata = {
            name: self.browser.text(self._selector(f"review_{name}"))
            for name in _METADATA_FIELDS
            if name != "keywords"
        }
        metadata["keywords"] = self._json(
            self.browser.text(self._selector("review_keywords")), list
        )
        frozen_metadata = {name: context.metadata.get(name) for name in _METADATA_FIELDS}
        if self._normalized(metadata) != self._normalized(frozen_metadata):
            raise self._contract_error()
        if any(not metadata[name] for name in _METADATA_FIELDS):
            raise self._contract_error()
        authors = self._json(self.browser.text(self._selector("review_authors")), list)
        declarations = self._json(
            self.browser.text(self._selector("review_declarations")), dict
        )
        displayed_files = self._json(
            self.browser.text(self._selector("review_files")), list
        )
        if (
            authors != self._expected_authors(context)
            or declarations != context.declarations
            or len(displayed_files) != len(context.files)
        ):
            raise self._contract_error()
        by_purpose: dict[str, dict[str, Any]] = {}
        for item in displayed_files:
            if not isinstance(item, dict) or not isinstance(item.get("purpose"), str):
                raise self._contract_error()
            if item["purpose"] in by_purpose:
                raise self._contract_error()
            by_purpose[item["purpose"]] = item

        files = []
        for upload in context.files:
            displayed = by_purpose.get(upload.purpose)
            if displayed is None:
                raise self._contract_error()
            size = self._verify_local_upload(upload)
            if (
                displayed.get("filename") != upload.filename
                or displayed.get("size_bytes") != size
                or isinstance(displayed.get("size_bytes"), bool)
            ):
                raise self._contract_error()
            if "platform_sha256" in displayed and (
                not isinstance(displayed["platform_sha256"], str)
                or displayed["platform_sha256"] != upload.sha256
            ):
                raise self._contract_error()
            files.append({"purpose": upload.purpose, "sha256": upload.sha256})
        return {
            **metadata,
            "authors": authors,
            "declarations": declarations,
            "files": files,
            "account": context.login_name,
            "external_manuscript_id": draft_id,
            "journal_id": context.journal_id,
            "journal_name": context.journal_name,
            "portal_id": context.portal_id,
            "manuscript_version_id": context.manuscript_version_id,
        }

    @staticmethod
    def _normalized(value: dict[str, Any]) -> str:
        try:
            return json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        except (TypeError, ValueError):
            raise EditorialManagerAdapter._contract_error() from None

    def prepare(self, context: AdapterContext) -> PreparationResult:
        try:
            self._validate_author_gender(context)
            self._login(context)
            draft_id = self._start_draft(context)
            self._fill_metadata(context)
            self._fill_authors(context)
            self._confirm_declarations(context)
            self._upload_and_verify(context, draft_id=draft_id)
            summary = self._read_review_summary(context, draft_id=draft_id)
            evidence = (
                EvidenceInput(
                    "before_final_submit", "image/png", self.browser.screenshot()
                ),
            )
            return PreparationResult(
                summary=summary, checkpoint={"draft_id": draft_id}, evidence=evidence
            )
        except AdapterExecutionError:
            raise
        except Exception as exc:
            raise self._contract_error() from exc

    def submit(
        self, context: AdapterContext, expected_summary: dict[str, Any]
    ) -> SubmissionReceipt:
        try:
            draft_id = context.checkpoint.get("draft_id")
            if not isinstance(draft_id, str) or not _DRAFT_ID.fullmatch(draft_id):
                raise self._contract_error()
            self._login(context)
            path = self._draft_url_path(self.config.draft_path, draft_id)
            self.browser.goto(self._url(context, path))
            actual_summary = self._read_review_summary(context, draft_id=draft_id)
            if self._normalized(actual_summary) != self._normalized(expected_summary):
                raise self._contract_error()
            self.browser.click(self._selector("final_submit"))
            self._assert_current_url(
                context, self._draft_url_path(self.config.receipt_path, draft_id)
            )
            try:
                external_id = self.browser.text(self._selector("receipt_id")).strip()
                status = self.browser.text(self._selector("receipt_status")).strip()
            except Exception:
                raise AdapterExecutionError(
                    "Editorial Manager did not return a clear submission receipt",
                    retryable=False,
                    code="RECEIPT_UNAVAILABLE",
                ) from None
            if not external_id or status != "SUBMITTED":
                raise AdapterExecutionError(
                    "Editorial Manager did not return a clear submission receipt",
                    retryable=False,
                    code="RECEIPT_UNAVAILABLE",
                )
            return SubmissionReceipt(
                external_manuscript_id=external_id,
                external_status=status,
                evidence=(
                    EvidenceInput(
                        "submission_receipt", "image/png", self.browser.screenshot()
                    ),
                ),
            )
        except AdapterExecutionError:
            raise
        except Exception as exc:
            raise self._contract_error() from exc
