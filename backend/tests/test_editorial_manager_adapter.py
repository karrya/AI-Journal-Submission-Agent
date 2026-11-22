from __future__ import annotations

import html
import json
import secrets
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from starlette.datastructures import UploadFile

from app.automation.adapters import (
    AdapterContext,
    AdapterContractError,
    AdapterExecutionError,
    FrozenUpload,
)
from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager import EditorialManagerAdapter
from app.automation.editorial_manager_config import EditorialManagerAdapterConfig
from app.automation.registry import AdapterRegistry
from app.models import ManuscriptFile, SubmissionFile
from test_submission_worker import pending_submission_task  # noqa: F401


ADAPTER_CONFIG = {
    "adapter_version": "1.0.0",
    "login_path": "/adapter/login",
    "new_submission_path": "/adapter/submission/new",
    "draft_path": "/adapter/submission/{draft_id}/review",
    "receipt_path": "/adapter/receipt/{draft_id}",
    "dom_version": "em-test-v1",
    "required_declarations": ["original_work"],
    "selectors": {
        "username": "#adapter-username",
        "password": "#adapter-password",
        "login": "#adapter-login",
        "account": "#account",
        "dom_version": "#dom-version",
        "required_fields": "#required-fields",
        "draft_id": "#submission-id",
        "article_type": "#article-type",
        "title": "#title",
        "abstract": "#abstract",
        "keywords": "#keywords",
        "language": "#language",
        "save_metadata": "#save-metadata",
        "author_name": "#author-{position}-name",
        "author_corresponding": "#author-{position}-corresponding",
        "save_authors": "#save-authors",
        "declaration": "#declaration-{name}",
        "save_declarations": "#save-declarations",
        "upload:main_document": "#main-document",
        "upload:cover_letter": "#cover-document",
        "upload": "#upload",
        "review_article_type": "#review-article-type",
        "review_title": "#review-title",
        "review_abstract": "#review-abstract",
        "review_keywords": "#review-keywords",
        "review_language": "#review-language",
        "review_authors": "#review-authors",
        "review_declarations": "#review-declarations",
        "review_files": "#review-files",
        "final_submit": "#submit",
        "receipt_id": "#receipt-id",
        "receipt_status": "#receipt-status",
    },
}

EXPECTED_REQUIRED_FIELDS = {
    "article_type",
    "title",
    "abstract",
    "keywords",
    "language",
    "authors",
    "declarations",
    "main_document",
}


def adapter_config() -> dict:
    return {
        **ADAPTER_CONFIG,
        "required_declarations": list(ADAPTER_CONFIG["required_declarations"]),
        "selectors": dict(ADAPTER_CONFIG["selectors"]),
    }


def _json(value) -> str:
    return html.escape(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _adapter_account(request: Request) -> str | None:
    token = request.cookies.get("em-test-session")
    return request.app.state.sessions.get(token) if token else None


def _adapter_draft(request: Request, submission_id: str) -> dict | None:
    account = _adapter_account(request)
    if account is None:
        return None
    return request.app.state.adapter_drafts.get(submission_id)


def _edit_page(request: Request, draft_id: str) -> HTMLResponse:
    app = request.app
    draft = app.state.adapter_drafts[draft_id]
    unknown = ["surprise_field"] if app.state.adapter_unknown_required else []
    required = sorted(EXPECTED_REQUIRED_FIELDS) + unknown
    if app.state.adapter_multi_file:
        required.append("cover_letter")
    dom_version = "drifted" if app.state.adapter_dom_drift else "em-test-v1"
    metadata = draft["metadata"]
    authors = draft["authors"]
    declarations = draft["declarations"]
    author_inputs = "".join(
        f'<input id="author-{index}-name" name="author-{index}-name" '
        f'value="{html.escape(str(author.get("display_name", "")))}">'
        f'<input id="author-{index}-corresponding" '
        f'name="author-{index}-corresponding" '
        f'value="{str(author.get("is_corresponding", False)).lower()}">'
        for index, author in enumerate(authors or [{}], start=1)
    )
    declaration_input = (
        '<input id="declaration-original_work" name="declaration-original_work" '
        f'value="{str(declarations.get("original_work", "")).lower()}">'
    )
    cover_input = (
        '<input id="cover-document" name="cover_document" type="file">'
        if app.state.adapter_multi_file
        else ""
    )
    body = (
        f'<div id="account">{html.escape(draft["account"])}</div>'
        f'<div id="dom-version">{dom_version}</div>'
        f'<div id="required-fields">{_json(required)}</div>'
        f'<div id="submission-id">{draft_id}</div>'
        f'<form method="post" action="/adapter/submission/{draft_id}/metadata">'
        f'<input id="article-type" name="article_type" value="{html.escape(metadata.get("article_type", ""))}">'
        f'<input id="title" name="title" value="{html.escape(metadata.get("title", ""))}">'
        f'<input id="abstract" name="abstract" value="{html.escape(metadata.get("abstract", ""))}">'
        f'<input id="keywords" name="keywords" value="{html.escape(json.dumps(metadata.get("keywords", [])))}">'
        f'<input id="language" name="language" value="{html.escape(metadata.get("language", ""))}">'
        '<button id="save-metadata" type="submit">Save metadata</button></form>'
        f'<form method="post" action="/adapter/submission/{draft_id}/authors">'
        f'{author_inputs}<button id="save-authors" type="submit">Save authors</button></form>'
        f'<form method="post" action="/adapter/submission/{draft_id}/declarations">'
        f'{declaration_input}<button id="save-declarations" type="submit">Save declarations</button></form>'
        f'<form method="post" action="/adapter/submission/{draft_id}/upload" '
        'enctype="multipart/form-data">'
        '<input id="main-document" name="document" type="file">'
        f'{cover_input}'
        '<button id="upload" type="submit">Upload</button></form>'
    )
    return HTMLResponse(f"<!doctype html><html><body>{body}</body></html>")


def _review_page(request: Request, draft_id: str) -> HTMLResponse:
    app = request.app
    draft = app.state.adapter_drafts[draft_id]
    metadata = dict(draft["metadata"])
    metadata.update(app.state.adapter_review_metadata_overrides)
    if app.state.adapter_review_title_override is not None:
        metadata["title"] = app.state.adapter_review_title_override
    files = []
    for item in draft["files"]:
        displayed = dict(item)
        mismatch = app.state.adapter_upload_mismatch
        if mismatch == "filename":
            displayed["filename"] = "changed.pdf"
        elif mismatch == "size":
            displayed["size_bytes"] += 1
        elif mismatch == "hash":
            displayed["platform_sha256"] = "0" * 64
        if not app.state.adapter_include_hash:
            displayed.pop("platform_sha256", None)
        files.append(displayed)
    body = (
        f'<div id="submission-id">{draft_id}</div>'
        f'<div id="review-article-type">{html.escape(metadata.get("article_type", ""))}</div>'
        f'<div id="review-title">{html.escape(metadata.get("title", ""))}</div>'
        f'<div id="review-abstract">{html.escape(metadata.get("abstract", ""))}</div>'
        f'<div id="review-keywords">{_json(metadata.get("keywords", []))}</div>'
        f'<div id="review-language">{html.escape(metadata.get("language", ""))}</div>'
        f'<div id="review-authors">{_json(draft["authors"])}</div>'
        f'<div id="review-declarations">{_json(draft["declarations"])}</div>'
        f'<div id="review-files">{_json(files)}</div>'
        f'<form method="post" action="/adapter/submission/{draft_id}/submit">'
        '<button id="submit" type="submit">Submit manuscript</button></form>'
    )
    return HTMLResponse(f"<!doctype html><html><body>{body}</body></html>")


def install_adapter_pages(em_server) -> None:
    """Add a full adapter contract only to this test's isolated simulator."""
    app = em_server.app
    if getattr(app.state, "adapter_pages_installed", False):
        return
    app.state.adapter_pages_installed = True
    app.state.adapter_drafts = {}
    app.state.adapter_submit_count = 0
    app.state.adapter_dom_drift = False
    app.state.adapter_unknown_required = False
    app.state.adapter_unexpected_redirect = False
    app.state.adapter_upload_mismatch = None
    app.state.adapter_include_hash = True
    app.state.adapter_receipt_available = True
    app.state.adapter_review_title_override = None
    app.state.adapter_review_metadata_overrides = {}
    app.state.adapter_redirect_stage = None
    app.state.adapter_multi_file = False

    def new_draft(account: str) -> dict:
        for draft in app.state.adapter_drafts.values():
            if draft["account"] == account:
                return draft
        draft_id = f"EM-{len(app.state.adapter_drafts) + 1:04d}"
        draft = {
            "account": account,
            "metadata": {},
            "authors": [],
            "declarations": {},
            "files": [],
        }
        app.state.adapter_drafts[draft_id] = draft
        return draft

    @app.get("/adapter/unexpected/{draft_id}/edit", response_class=HTMLResponse)
    async def adapter_unexpected_edit(request: Request, draft_id: str):
        if _adapter_draft(request, draft_id) is None:
            return HTMLResponse("Unknown draft", status_code=404)
        return _edit_page(request, draft_id)

    @app.get("/adapter/unexpected/{draft_id}/review", response_class=HTMLResponse)
    async def adapter_unexpected_review(request: Request, draft_id: str):
        if _adapter_draft(request, draft_id) is None:
            return HTMLResponse("Unknown draft", status_code=404)
        return _review_page(request, draft_id)

    @app.get("/adapter/login", response_class=HTMLResponse)
    async def adapter_login_form():
        return HTMLResponse(
            '<form method="post" action="/adapter/login">'
            '<input id="adapter-username" name="username">'
            '<input id="adapter-password" name="password" type="password">'
            '<button id="adapter-login" type="submit">Login</button></form>'
        )

    @app.post("/adapter/login")
    async def adapter_login(request: Request):
        form = await request.form()
        if not secrets.compare_digest(
            str(form.get("username", "")), "author@example.test"
        ) or not secrets.compare_digest(str(form.get("password", "")), "test-password"):
            return HTMLResponse("Invalid credentials", status_code=403)
        if app.state.adapter_unexpected_redirect:
            return RedirectResponse("https://unapproved.example/submit", status_code=303)
        token = secrets.token_urlsafe(32)
        app.state.sessions[token] = "author@example.test"
        new_draft("author@example.test")
        target = (
            "/adapter/login"
            if app.state.adapter_redirect_stage == "login"
            else "/adapter/submission/new"
        )
        response = RedirectResponse(target, status_code=303)
        response.set_cookie("em-test-session", token, httponly=True, samesite="strict")
        return response

    @app.get("/adapter/submission/new", response_class=HTMLResponse)
    async def adapter_new(request: Request):
        account = _adapter_account(request)
        if account is None:
            return HTMLResponse("Authentication required", status_code=401)
        draft = new_draft(account)
        draft_id = next(
            key for key, value in app.state.adapter_drafts.items() if value is draft
        )
        if app.state.adapter_redirect_stage == "second_upload" and draft["files"]:
            return RedirectResponse(
                f"/adapter/unexpected/{draft_id}/edit", status_code=303
            )
        return _edit_page(request, draft_id)

    @app.post("/adapter/submission/{draft_id}/metadata", response_class=HTMLResponse)
    async def adapter_metadata(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        form = await request.form()
        draft["metadata"] = {
            "article_type": str(form.get("article_type", "")),
            "title": str(form.get("title", "")),
            "abstract": str(form.get("abstract", "")),
            "keywords": json.loads(str(form.get("keywords", "[]"))),
            "language": str(form.get("language", "")),
        }
        if app.state.adapter_redirect_stage == "metadata":
            return RedirectResponse(
                f"/adapter/unexpected/{draft_id}/edit", status_code=303
            )
        return RedirectResponse("/adapter/submission/new", status_code=303)

    @app.post("/adapter/submission/{draft_id}/authors", response_class=HTMLResponse)
    async def adapter_authors(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        form = await request.form()
        authors = []
        for position in range(1, 10):
            name = form.get(f"author-{position}-name")
            if name is None:
                continue
            authors.append(
                {
                    "display_name": str(name),
                    "position": position,
                    "is_corresponding": form.get(
                        f"author-{position}-corresponding"
                    )
                    == "true",
                }
            )
        draft["authors"] = authors
        if app.state.adapter_redirect_stage == "authors":
            return RedirectResponse(
                f"/adapter/unexpected/{draft_id}/edit", status_code=303
            )
        return RedirectResponse("/adapter/submission/new", status_code=303)

    @app.post("/adapter/submission/{draft_id}/declarations", response_class=HTMLResponse)
    async def adapter_declarations(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        form = await request.form()
        draft["declarations"] = {
            "original_work": form.get("declaration-original_work") == "true"
        }
        if app.state.adapter_redirect_stage == "declarations":
            return RedirectResponse(
                f"/adapter/unexpected/{draft_id}/edit", status_code=303
            )
        return RedirectResponse("/adapter/submission/new", status_code=303)

    @app.post("/adapter/submission/{draft_id}/upload")
    async def adapter_upload(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        form = await request.form()
        document = None
        purpose = ""
        for candidate_purpose, field in (
            ("main_document", "document"),
            ("cover_letter", "cover_document"),
        ):
            candidate = form.get(field)
            if isinstance(candidate, UploadFile) and candidate.filename:
                document = candidate
                purpose = candidate_purpose
                break
        if document is None:
            return HTMLResponse("Upload required", status_code=422)
        content = await document.read()
        await document.close()
        for item in form.values():
            if isinstance(item, UploadFile) and item is not document:
                await item.close()
        draft["files"] = [
            item for item in draft["files"] if item["purpose"] != purpose
        ]
        draft["files"].append(
            {
                "purpose": purpose,
                "filename": document.filename,
                "size_bytes": len(content),
                "platform_sha256": sha256(content).hexdigest(),
            }
        )
        target = (
            f"/adapter/unexpected/{draft_id}/review"
            if app.state.adapter_redirect_stage == "upload"
            else f"/adapter/submission/{draft_id}/review"
        )
        return RedirectResponse(target, status_code=303)

    @app.get("/adapter/submission/{draft_id}/review", response_class=HTMLResponse)
    async def adapter_review(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        if not draft["files"]:
            return HTMLResponse("Upload required", status_code=409)
        if app.state.adapter_redirect_stage == "draft":
            return RedirectResponse(
                f"/adapter/unexpected/{draft_id}/review", status_code=303
            )
        return _review_page(request, draft_id)

    @app.post("/adapter/submission/{draft_id}/submit")
    async def adapter_submit(request: Request, draft_id: str):
        draft = _adapter_draft(request, draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        app.state.adapter_submit_count += 1
        return RedirectResponse(f"/adapter/receipt/{draft_id}", status_code=303)

    @app.get("/adapter/receipt/{draft_id}", response_class=HTMLResponse)
    async def adapter_receipt(request: Request, draft_id: str):
        if _adapter_draft(request, draft_id) is None:
            return HTMLResponse("Unknown draft", status_code=404)
        if not app.state.adapter_receipt_available:
            return HTMLResponse('<div id="receipt-pending">Receipt pending</div>')
        return HTMLResponse(
            f'<div id="receipt-id">{draft_id}</div>'
            '<div id="receipt-status">SUBMITTED</div>'
        )


@pytest.fixture
def adapter_context(
    em_server,
    db_session,
    pending_submission_task,  # noqa: F811
    submission_records,
    test_storage_root,
    tmp_path,
) -> AdapterContext:
    install_adapter_pages(em_server)
    portal = submission_records.portal
    portal.final_url = em_server.url
    portal.normalized_host = em_server.host
    portal.adapter_allowed_domains = [em_server.host]
    portal.adapter_capability_config = adapter_config()
    db_session.commit()
    snapshot = db_session.scalar(
        select(SubmissionFile).where(
            SubmissionFile.submission_task_id == pending_submission_task.id
        )
    )
    assert snapshot is not None
    manuscript_file = db_session.get(ManuscriptFile, snapshot.manuscript_file_id)
    assert manuscript_file is not None
    upload = tmp_path / snapshot.original_filename
    upload.write_bytes((test_storage_root / manuscript_file.storage_path).read_bytes())
    return AdapterContext(
        portal_url=portal.final_url,
        allowed_hosts=(em_server.host,),
        login_name="author@example.test",
        secret="test-password",
        metadata=dict(pending_submission_task.metadata_snapshot),
        authors=tuple(
            dict(author) for author in pending_submission_task.authors_snapshot
        ),
        declarations=dict(pending_submission_task.declarations),
        files=(
            FrozenUpload(
                path=upload,
                purpose=snapshot.purpose,
                filename=snapshot.original_filename,
                sha256=snapshot.sha256,
            ),
        ),
        checkpoint=dict(pending_submission_task.checkpoint),
    )


@pytest.fixture
def adapter(em_server):
    install_adapter_pages(em_server)
    with AutomationBrowser(em_server.policy, headless=True, timeout_ms=1_000) as browser:
        yield EditorialManagerAdapter(
            browser, config=EditorialManagerAdapterConfig.model_validate(adapter_config())
        )


def test_editorial_manager_prepares_exact_snapshot(adapter, adapter_context):
    result = adapter.prepare(adapter_context)

    assert result.summary["title"] == "Frozen study v1"
    assert result.summary["authors"] == [
        {
            "display_name": "Submission Author",
            "position": 1,
            "is_corresponding": True,
        }
    ]
    assert result.summary["declarations"] == {"original_work": True}
    assert result.summary["files"] == [
        {"purpose": "main_document", "sha256": adapter_context.files[0].sha256}
    ]
    assert result.checkpoint["draft_id"] == "EM-0001"
    assert any(item.kind == "before_final_submit" for item in result.evidence)
    assert result.evidence[0].content.startswith(b"\x89PNG\r\n\x1a\n")
    assert set(result.checkpoint) == {"draft_id"}
    assert "test-password" not in repr(result.checkpoint)


def test_platform_hash_is_optional_and_not_claimed_when_absent(
    em_server, adapter, adapter_context
):
    em_server.app.state.adapter_include_hash = False
    result = adapter.prepare(adapter_context)
    assert result.summary["files"] == [
        {"purpose": "main_document", "sha256": adapter_context.files[0].sha256}
    ]
    assert "platform_hash_verified" not in result.summary


@pytest.mark.parametrize(
    ("field", "altered"),
    [
        ("article_type", "changed"),
        ("title", "changed"),
        ("abstract", "changed"),
        ("keywords", ["changed"]),
        ("language", "fr"),
    ],
)
def test_prepare_rejects_altered_frozen_metadata(
    em_server, adapter, adapter_context, field, altered
):
    em_server.app.state.adapter_review_metadata_overrides = {field: altered}
    with pytest.raises(AdapterContractError):
        adapter.prepare(adapter_context)
    assert em_server.app.state.adapter_submit_count == 0


@pytest.mark.parametrize(
    ("field", "altered"),
    [
        ("article_type", "changed"),
        ("title", "changed"),
        ("abstract", "changed"),
        ("keywords", ["changed"]),
        ("language", "fr"),
    ],
)
def test_submit_rejects_altered_platform_metadata(
    em_server, adapter, adapter_context, field, altered
):
    prepared = adapter.prepare(adapter_context)
    em_server.app.state.adapter_review_metadata_overrides = {field: altered}
    context = AdapterContext(
        **{**adapter_context.__dict__, "checkpoint": prepared.checkpoint}
    )
    with pytest.raises(AdapterContractError):
        adapter.submit(context, prepared.summary)
    assert em_server.app.state.adapter_submit_count == 0


@pytest.mark.parametrize(
    "stage", ["login", "metadata", "authors", "declarations", "upload"]
)
def test_prepare_rejects_unexpected_same_origin_transition(
    em_server, adapter, adapter_context, stage
):
    em_server.app.state.adapter_redirect_stage = stage
    with pytest.raises(AdapterContractError):
        adapter.prepare(adapter_context)
    assert em_server.app.state.adapter_submit_count == 0


def test_prepare_rejects_second_upload_navigation_redirect(
    em_server, adapter, adapter_context, tmp_path
):
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF-1.4\nsecond frozen upload\n%%EOF\n")
    context = AdapterContext(
        **{
            **adapter_context.__dict__,
            "files": (
                *adapter_context.files,
                FrozenUpload(
                    path=cover,
                    purpose="cover_letter",
                    filename="cover.pdf",
                    sha256=sha256(cover.read_bytes()).hexdigest(),
                ),
            ),
        }
    )
    em_server.app.state.adapter_multi_file = True
    em_server.app.state.adapter_redirect_stage = "second_upload"

    with pytest.raises(AdapterContractError):
        adapter.prepare(context)

    draft = em_server.app.state.adapter_drafts["EM-0001"]
    assert [item["purpose"] for item in draft["files"]] == ["main_document"]
    assert em_server.app.state.adapter_submit_count == 0


def test_submit_rejects_unexpected_same_origin_draft_redirect(
    em_server, adapter, adapter_context
):
    prepared = adapter.prepare(adapter_context)
    em_server.app.state.adapter_redirect_stage = "draft"
    context = AdapterContext(
        **{**adapter_context.__dict__, "checkpoint": prepared.checkpoint}
    )
    with pytest.raises(AdapterContractError):
        adapter.submit(context, prepared.summary)
    assert em_server.app.state.adapter_submit_count == 0


def test_editorial_manager_refuses_changed_review_summary(
    em_server, adapter, adapter_context
):
    prepared = adapter.prepare(adapter_context)
    context = AdapterContext(
        **{
            **adapter_context.__dict__,
            "checkpoint": prepared.checkpoint,
        }
    )
    with pytest.raises(AdapterContractError):
        adapter.submit(context, {**prepared.summary, "title": "changed"})
    assert em_server.app.state.adapter_submit_count == 0


def test_editorial_manager_returns_receipt_and_png_evidence(
    em_server, adapter, adapter_context
):
    prepared = adapter.prepare(adapter_context)
    context = AdapterContext(
        **{**adapter_context.__dict__, "checkpoint": prepared.checkpoint}
    )
    receipt = adapter.submit(context, prepared.summary)
    assert receipt.external_manuscript_id == "EM-0001"
    assert receipt.external_status == "SUBMITTED"
    assert receipt.evidence[0].kind == "submission_receipt"
    assert receipt.evidence[0].content_type == "image/png"
    assert receipt.evidence[0].content.startswith(b"\x89PNG\r\n\x1a\n")
    assert em_server.app.state.adapter_submit_count == 1


@pytest.mark.parametrize(
    "behavior",
    ["dom_drift", "unknown_required", "filename", "size", "hash"],
)
def test_prepare_fails_closed_before_final_submit(
    em_server, adapter, adapter_context, behavior
):
    if behavior == "dom_drift":
        em_server.app.state.adapter_dom_drift = True
    elif behavior == "unknown_required":
        em_server.app.state.adapter_unknown_required = True
    else:
        em_server.app.state.adapter_upload_mismatch = behavior
    with pytest.raises(AdapterContractError):
        adapter.prepare(adapter_context)
    assert em_server.app.state.adapter_submit_count == 0


def test_unexpected_redirect_fails_closed(em_server, adapter, adapter_context):
    em_server.app.state.adapter_unexpected_redirect = True
    with pytest.raises(AdapterContractError):
        adapter.prepare(adapter_context)
    assert em_server.app.state.adapter_submit_count == 0


def test_missing_clear_receipt_is_not_success(em_server, adapter, adapter_context):
    prepared = adapter.prepare(adapter_context)
    em_server.app.state.adapter_receipt_available = False
    context = AdapterContext(
        **{**adapter_context.__dict__, "checkpoint": prepared.checkpoint}
    )
    with pytest.raises(AdapterExecutionError) as caught:
        adapter.submit(context, prepared.summary)
    assert caught.value.code == "RECEIPT_UNAVAILABLE"
    assert em_server.app.state.adapter_submit_count == 1


@pytest.mark.parametrize("path", ["https://example.test/login", "../login", "//host/login"])
def test_config_rejects_absolute_or_escaping_paths(path):
    values = adapter_config()
    values["login_path"] = path
    with pytest.raises(ValidationError):
        EditorialManagerAdapterConfig.model_validate(values)


@pytest.mark.parametrize("key,value", [("title", ""), ("unknown", "#unknown")])
def test_config_rejects_empty_or_unknown_selectors(key, value):
    values = adapter_config()
    values["selectors"][key] = value
    with pytest.raises(ValidationError):
        EditorialManagerAdapterConfig.model_validate(values)


def test_registry_rejects_other_platforms_and_versions(em_server):
    portal = SimpleNamespace(
        platform_code="EDITORIAL_MANAGER",
        adapter_code="EDITORIAL_MANAGER",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        support_status="SUPPORTED",
        verification_status="VERIFIED",
        adapter_allowed_domains=[em_server.host],
        adapter_capability_config=adapter_config(),
    )
    registry = AdapterRegistry(allow_loopback=True).for_portal(portal)
    with pytest.raises(AdapterExecutionError) as unsupported:
        registry.get("OTHER", "1.0.0")
    assert unsupported.value.code == "ADAPTER_UNSUPPORTED"
    with pytest.raises(AdapterExecutionError) as mismatch:
        registry.get("EDITORIAL_MANAGER", "2.0.0")
    assert mismatch.value.code == "ADAPTER_UNSUPPORTED"
