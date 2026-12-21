"""A multi-step, selector-independent submission site for local tests."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse


def create_universal_submission_app(storage_root: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.drafts = {}
    app.state.draft_count = 0
    app.state.submit_count = 0
    app.state.uploads = {}
    app.state.unknown_required = False
    app.state.review_override = None
    app.state.receipt_available = True
    app.state.external_id = "AI-MS-0001"

    def layout(title: str, body: str) -> str:
        return f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"

    def authenticated(request: Request) -> bool:
        return request.cookies.get("ai_session") == "synthetic-session"

    def login_page() -> str:
        return layout(
            "Sign In",
            """<h1>Sign In</h1><form method="post" action="/login">
            <label for="email">Email</label><input id="email" name="email" required>
            <label for="password">Password</label><input id="password" name="password" type="password" required>
            <button type="submit">Sign In</button></form>""",
        )

    def draft_or_login(request: Request, draft_id: str):
        if not authenticated(request):
            return RedirectResponse("/login", status_code=303)
        draft = app.state.drafts.get(draft_id)
        if draft is None:
            return HTMLResponse("Unknown draft", status_code=404)
        return draft

    @app.get("/login", response_class=HTMLResponse)
    async def login():
        return login_page()

    @app.post("/login")
    async def login_submit(email: str = Form(...), password: str = Form(...)):
        if not email or not password:
            return login_page()
        response = RedirectResponse("/submission/start", status_code=303)
        response.set_cookie("ai_session", "synthetic-session", httponly=True)
        return response

    @app.get("/submission/start", response_class=HTMLResponse)
    async def start(request: Request):
        if not authenticated(request):
            return RedirectResponse("/login", status_code=303)
        existing = "".join(
            f'<a role="button" href="/draft/{draft_id}/metadata" '
            f'data-draft-title="{draft["title"]}">{draft["title"] or draft_id}</a>'
            for draft_id, draft in app.state.drafts.items()
        )
        return layout(
            "Start Submission",
            f"""<h1>Start Submission</h1><form method="post" action="/submission/new">
            <button type="submit">Start New Submission</button></form>{existing}""",
        )

    @app.post("/submission/new")
    async def new_submission(request: Request):
        if not authenticated(request):
            return RedirectResponse("/login", status_code=303)
        app.state.draft_count += 1
        draft_id = f"AI-DRAFT-{app.state.draft_count:04d}"
        app.state.drafts[draft_id] = {
            "title": "",
            "abstract": "",
            "keywords": "",
            "article_type": "",
            "author": "",
            "corresponding": False,
            "language": "en",
            "files": [],
            "file_meta": {},
        }
        return RedirectResponse(f"/draft/{draft_id}/metadata", status_code=303)

    @app.get("/draft/{draft_id}/metadata", response_class=HTMLResponse)
    async def metadata(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        special = (
            '<label for="special">Special Required Question</label>'
            '<input id="special" name="special" required>'
            if app.state.unknown_required
            else ""
        )
        return layout(
            "Metadata",
            f"""<h1>Metadata</h1><form method="post" action="/draft/{draft_id}/metadata">
            <label for="title">Title</label><input id="title" name="title" value="{draft['title']}" required>
            <label for="abstract">Abstract</label><textarea id="abstract" name="abstract" required>{draft['abstract']}</textarea>
            <label for="keywords">Keywords</label><input id="keywords" name="keywords" value="{draft['keywords']}">
            <label for="article-type">Article Type</label><input id="article-type" name="article_type" value="{draft['article_type']}" required>
            {special}<button type="submit">Next</button></form>""",
        )

    @app.post("/draft/{draft_id}/metadata")
    async def metadata_submit(
        request: Request,
        draft_id: str,
        title: str = Form(...),
        abstract: str = Form(...),
        keywords: str = Form(""),
        article_type: str = Form(...),
    ):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        if app.state.unknown_required:
            form = await request.form()
            if not str(form.get("special") or "").strip():
                return HTMLResponse("Special answer required", status_code=422)
        draft.update(
            title=title,
            abstract=abstract,
            keywords=keywords,
            article_type=article_type,
        )
        return RedirectResponse(f"/draft/{draft_id}/authors", status_code=303)

    @app.get("/draft/{draft_id}/authors", response_class=HTMLResponse)
    async def authors(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        checked = "checked" if draft["corresponding"] else ""
        return layout(
            "Authors",
            f"""<h1>Authors</h1><form method="post" action="/draft/{draft_id}/authors">
            <label for="author">Author Name</label><input id="author" name="author" value="{draft['author']}" required>
            <label for="corresponding">Corresponding Author</label><input id="corresponding" name="corresponding" type="checkbox" {checked}>
            <button type="submit">Next</button></form>""",
        )

    @app.post("/draft/{draft_id}/authors")
    async def authors_submit(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        form = await request.form()
        draft["author"] = str(form.get("author") or "")
        draft["corresponding"] = form.get("corresponding") is not None
        return RedirectResponse(f"/draft/{draft_id}/files", status_code=303)

    @app.get("/draft/{draft_id}/files", response_class=HTMLResponse)
    async def files(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        uploaded = "".join(
            f'<div data-uploaded-file="{name}" '
            f'data-file-sha256="{draft["file_meta"][name]["sha256"]}" '
            f'data-file-size="{draft["file_meta"][name]["size_bytes"]}" '
            f'data-file-purpose="main_manuscript">{name}</div>'
            for name in draft["files"]
        )
        return layout(
            "Files",
            f"""<h1>Files</h1><form method="post" action="/draft/{draft_id}/files" enctype="multipart/form-data">
            <label for="file">Manuscript File</label><input id="file" name="file" type="file" required>
            <button type="submit">Save File</button></form>
            {uploaded}<form method="post" action="/draft/{draft_id}/review">
            <button type="submit">Next</button></form>""",
        )

    @app.post("/draft/{draft_id}/files")
    async def files_submit(request: Request, draft_id: str, file: UploadFile | None = None):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        if file is not None and file.filename:
            content = await file.read()
            digest = sha256(content).hexdigest()
            if file.filename not in draft["files"]:
                draft["files"].append(file.filename)
            draft["file_meta"][file.filename] = {
                "sha256": digest,
                "size_bytes": len(content),
            }
            app.state.uploads.setdefault(file.filename, []).append(digest)
        return RedirectResponse(f"/draft/{draft_id}/files", status_code=303)

    @app.post("/draft/{draft_id}/review")
    async def review_redirect(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        return RedirectResponse(f"/draft/{draft_id}/review", status_code=303)

    @app.get("/draft/{draft_id}/review", response_class=HTMLResponse)
    async def review(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        title = app.state.review_override or draft["title"]
        files = "".join(
            f'<span data-ai-file="{name}">{name}</span>' for name in draft["files"]
        )
        return layout(
            "Review Submission",
            f"""<main data-ai-review="true"><h1>Review Submission</h1>
            <p>Title: {title}</p><p>Abstract: {draft['abstract']}</p>
            <p>Keywords: {draft['keywords']}</p><p>Language: {draft['language']}</p>
            <div>Authors: <span data-ai-author>{draft['author']}</span></div>
            <div>Files: {files}</div><p>Article Type: {draft['article_type']}</p>
            </main><form method="post" action="/draft/{draft_id}/submit">
            <button type="submit">Submit Manuscript</button></form>""",
        )

    @app.post("/draft/{draft_id}/submit")
    async def submit(request: Request, draft_id: str):
        draft = draft_or_login(request, draft_id)
        if not isinstance(draft, dict):
            return draft
        app.state.submit_count += 1
        if not app.state.receipt_available:
            return HTMLResponse("Submission result pending", status_code=202)
        return RedirectResponse(f"/receipt/{app.state.external_id}", status_code=303)

    @app.get("/receipt/{external_id}", response_class=HTMLResponse)
    async def receipt(external_id: str):
        return layout(
            "Submission Receipt",
            f"""<h1>Submission Receipt</h1>
            <div data-ai-review="true" aria-label="Manuscript ID">{external_id}</div>
            <div data-ai-review="true" aria-label="Submission Status">SUBMITTED</div>""",
        )

    return app
