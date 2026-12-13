"""A deterministic, local-only Editorial Manager test application."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

TEST_USERNAME = "author@example.test"
TEST_PASSWORD = "test-password"
TEST_CAPTCHA = "TEST-CAPTCHA"


@dataclass
class SimulatorBehavior:
    captcha: bool = False
    dom_drift: bool = False
    submit_timeout_seconds: float = 0.0
    receipt_available: bool = True


def _page(body: str) -> str:
    return f"<!doctype html><html><head><title>Editorial Manager</title></head><body>{body}</body></html>"


def _login_page(behavior: SimulatorBehavior) -> str:
    suffix = "-drift" if behavior.dom_drift else ""
    captcha = ""
    if behavior.captcha:
        captcha = (
            '<label id="captcha-challenge">TEST-CAPTCHA</label>'
            '<input id="captcha" name="captcha" type="text">'
        )
    return _page(
        "<h1>Editorial Manager Login</h1>"
        '<form method="post" action="/login">'
        f'<input id="username{suffix}" name="username" type="text">'
        f'<input id="password{suffix}" name="password" type="password">'
        f"{captcha}"
        f'<button id="login{suffix}" type="submit">Login</button>'
        "</form>"
    )


def _account(request: Request) -> str | None:
    token = request.cookies.get("em-test-session")
    if token is None:
        return None
    return request.app.state.sessions.get(token)


def _authorized(account: str | None, body: str) -> Response:
    if account is None:
        return HTMLResponse(_page("<h1>Authentication required</h1>"), status_code=401)
    return HTMLResponse(body)


def _submission_id(app: FastAPI, account: str) -> str:
    existing = app.state.account_submissions.get(account)
    if existing is not None:
        return existing
    number = app.state.next_submission
    app.state.next_submission += 1
    submission_id = f"EM-{number:04d}"
    app.state.account_submissions[account] = submission_id
    return submission_id


def _new_submission_page(app: FastAPI, account: str) -> str:
    submission_id = _submission_id(app, account)
    suffix = "-drift" if app.state.behavior.dom_drift else ""
    dom_version = "drift" if suffix else "stable"
    return _page(
        f'<div id="account">{account}</div>'
        f'<div id="dom-version">{dom_version}</div>'
        f'<div id="submission-id">{submission_id}</div>'
        f'<form method="post" action="/submission/{submission_id}/upload" enctype="multipart/form-data">'
        f'<input id="main-document{suffix}" name="document" type="file">'
        '<button id="upload" type="submit">Upload</button>'
        "</form>"
    )


def _review_page(submission_id: str, digest: str) -> str:
    return _page(
        f'<div id="submission-id">{submission_id}</div>'
        f'<div id="upload-sha256">{digest}</div>'
        f'<form method="post" action="/submission/{submission_id}/submit">'
        '<button id="submit" type="submit">Submit manuscript</button>'
        "</form>"
    )


def create_em_app(upload_root: Path) -> FastAPI:
    """Build isolated state; callers must only serve it on 127.0.0.1."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.upload_root = upload_root
    app.state.behavior = SimulatorBehavior()
    app.state.sessions = {}
    app.state.account_submissions = {}
    app.state.next_submission = 1
    app.state.upload_hashes = {}
    app.state.submitted = set()
    app.state.login_error_override = None
    app.state.login_redirect_override = None
    app.state.login_account_override = None

    @app.get("/", response_class=HTMLResponse)
    @app.get("/login", response_class=HTMLResponse)
    async def login_form() -> HTMLResponse:
        return HTMLResponse(_login_page(app.state.behavior))

    @app.post("/login", response_class=HTMLResponse)
    async def login(
        username: str = Form(default=""),
        password: str = Form(default=""),
        captcha: str = Form(default=""),
    ) -> Response:
        if not secrets.compare_digest(username, TEST_USERNAME):
            return HTMLResponse(
                _page(f'<div id="login-error">{app.state.login_error_override or "ACCOUNT_NOT_FOUND"}</div>'),
                status_code=403,
            )
        if not secrets.compare_digest(password, TEST_PASSWORD):
            return HTMLResponse(
                _page(f'<div id="login-error">{app.state.login_error_override or "INVALID_CREDENTIALS"}</div>'),
                status_code=403,
            )
        if app.state.behavior.captcha and not secrets.compare_digest(
            captcha, TEST_CAPTCHA
        ):
            return HTMLResponse(_page("<h1>CAPTCHA required</h1>"), status_code=403)
        token = secrets.token_urlsafe(32)
        account = app.state.login_account_override or username
        app.state.sessions[token] = account
        response = RedirectResponse(
            app.state.login_redirect_override or "/submission/new", status_code=303
        )
        response.set_cookie(
            "em-test-session", token, httponly=True, secure=False, samesite="strict"
        )
        return response

    @app.get("/submission/new", response_class=HTMLResponse)
    async def new_submission(request: Request) -> Response:
        account = _account(request)
        if account is None:
            return _authorized(account, "")
        return HTMLResponse(_new_submission_page(app, account))

    @app.post("/submission/{submission_id}/upload", response_class=HTMLResponse)
    async def upload(
        request: Request, submission_id: str, document: UploadFile = File(...)
    ) -> Response:
        account = _account(request)
        if account is None:
            return _authorized(account, "")
        if request.app.state.account_submissions.get(account) != submission_id:
            return HTMLResponse("Unknown submission", status_code=404)
        digest = sha256()
        destination = upload_root / f"{submission_id}-document.bin"
        try:
            with destination.open("xb") as stream:
                while chunk := await document.read(64 * 1024):
                    digest.update(chunk)
                    stream.write(chunk)
        finally:
            await document.close()
        hex_digest = digest.hexdigest()
        request.app.state.upload_hashes[submission_id] = hex_digest
        return RedirectResponse(f"/submission/{submission_id}/review", status_code=303)

    @app.get("/submission/{submission_id}/review", response_class=HTMLResponse)
    async def review(request: Request, submission_id: str) -> Response:
        account = _account(request)
        if account is None:
            return _authorized(account, "")
        digest = request.app.state.upload_hashes.get(submission_id)
        if digest is None:
            return HTMLResponse("Upload required", status_code=409)
        return HTMLResponse(_review_page(submission_id, digest))

    @app.post("/submission/{submission_id}/submit")
    async def submit(request: Request, submission_id: str) -> Response:
        account = _account(request)
        if account is None:
            return _authorized(account, "")
        if submission_id not in request.app.state.upload_hashes:
            return HTMLResponse("Upload required", status_code=409)
        delay = request.app.state.behavior.submit_timeout_seconds
        if delay:
            await asyncio.sleep(delay)
        request.app.state.submitted.add(submission_id)
        return RedirectResponse(f"/receipt/{submission_id}", status_code=303)

    @app.get("/receipt/{submission_id}", response_class=HTMLResponse)
    async def receipt(request: Request, submission_id: str) -> Response:
        account = _account(request)
        if account is None:
            return _authorized(account, "")
        if submission_id not in request.app.state.submitted:
            return HTMLResponse("Submission not complete", status_code=409)
        if not request.app.state.behavior.receipt_available:
            return HTMLResponse(
                _page('<div id="receipt-pending">Receipt pending</div>')
            )
        return HTMLResponse(
            _page(
                f'<div id="receipt-id">{submission_id}</div>'
                '<div id="receipt-status">SUBMITTED</div>'
            )
        )

    @app.get("/redirect/unapproved")
    async def redirect_unapproved() -> RedirectResponse:
        return RedirectResponse("https://unapproved.example/submit", status_code=302)

    @app.get("/subresource", response_class=HTMLResponse)
    async def unapproved_subresource() -> HTMLResponse:
        return HTMLResponse(
            _page('<script src="https://unapproved.example/blocked.js"></script>')
        )

    return app
