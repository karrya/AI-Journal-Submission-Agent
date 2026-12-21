import socket
import threading
import time
from hashlib import sha256
from types import SimpleNamespace

import pytest
import uvicorn
from sqlalchemy import select

from app.automation.adapters import (
    AdapterExecutionError,
    EvidenceInput,
    PreparationResult,
)
from app.automation.ai_browser import ControlledAIBrowser
from app.models import SubmissionFile
from app.services.credentials import DEFAULT_KEYCHAIN_SERVICE
from test_universal_submission_start import (
    grant_start_permissions,
    prepare_material,
    start,
)
from universal_submission_simulator import create_universal_submission_app


@pytest.fixture(autouse=True)
def enable_universal_ai(monkeypatch):
    monkeypatch.setenv("SUBMISSION_AI_AUTOMATION_ENABLED", "true")


@pytest.fixture
def universal_server(tmp_path):
    app = create_universal_submission_app(tmp_path)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    host, port = listener.getsockname()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            access_log=False,
            log_level="error",
            lifespan="off",
            ws="none",
        )
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    if not server.started:
        listener.close()
        raise RuntimeError("Universal submission simulator did not start")
    origin = f"http://{host}:{port}"
    try:
        yield SimpleNamespace(
            app=app, host=host, port=port, origin=origin, url=f"{origin}/login"
        )
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


class ScriptedUniversalModel:
    def __init__(self, *, crash_after_save=False):
        self.crash_after_save = crash_after_save
        self.crashed = False

    @staticmethod
    def _target(observation, control_id, **values):
        return {
            "control_id": control_id,
            "observation_id": observation["observation_id"],
            **values,
        }

    def propose(self, observation):
        controls = observation["controls"]
        buttons = observation["buttons"]
        heading = observation["heading"].casefold()
        if any(
            item["label"] == "Special Required Question"
            and item["required"]
            and not item["filled"]
            for item in controls
        ):
            return {"kind": "handoff", "reason": "DATA_INCOMPLETE"}
        if "sign in" in heading:
            for label, field in (("Email", "login_name"), ("Password", "secret")):
                control = next(item for item in controls if item["label"] == label)
                if not control["filled"]:
                    return self._target(
                        observation,
                        control["control_id"],
                        kind="fill",
                        field_key=field,
                    )
            button = next(item for item in buttons if item["label"] == "Sign In")
            return self._target(
                observation, button["control_id"], kind="click", intent="sign_in"
            )
        if "start submission" in heading:
            button = next(
                item for item in buttons if item["label"] == "Start New Submission"
            )
            return self._target(
                observation, button["control_id"], kind="click", intent="save_draft"
            )
        if heading == "metadata":
            for label, field in (
                ("Title", "title"),
                ("Abstract", "abstract"),
                ("Keywords", "keywords"),
                ("Article Type", "article_type"),
            ):
                control = next(item for item in controls if item["label"] == label)
                if not control["filled"]:
                    return self._target(
                        observation,
                        control["control_id"],
                        kind="fill",
                        field_key=field,
                    )
            button = next(item for item in buttons if item["label"] == "Next")
            return self._target(
                observation, button["control_id"], kind="click", intent="next"
            )
        if heading == "authors":
            author = next(item for item in controls if item["label"] == "Author Name")
            if not author["filled"]:
                return self._target(
                    observation,
                    author["control_id"],
                    kind="fill",
                    field_key="author.1.display_name",
                )
            corresponding = next(
                item for item in controls if item["label"] == "Corresponding Author"
            )
            if not corresponding["checked"]:
                return self._target(
                    observation,
                    corresponding["control_id"],
                    kind="check",
                    field_key="author.1.is_corresponding",
                    checked=True,
                )
            button = next(item for item in buttons if item["label"] == "Next")
            return self._target(
                observation, button["control_id"], kind="click", intent="next"
            )
        if heading == "files":
            file_control = next(
                item for item in controls if item["input_type"] == "file"
            )
            uploaded = any(
                item["filename"] == "main.pdf"
                for item in observation["uploaded_files"]
            )
            if uploaded and not file_control["filled"]:
                if self.crash_after_save and not self.crashed:
                    self.crashed = True
                    raise AdapterExecutionError(
                        "injected crash after remote upload",
                        retryable=True,
                        code="INJECTED_CRASH",
                    )
                button = next(item for item in buttons if item["label"] == "Next")
                return self._target(
                    observation, button["control_id"], kind="click", intent="next"
                )
            if file_control["filled"]:
                button = next(item for item in buttons if item["label"] == "Save File")
                return self._target(
                    observation,
                    button["control_id"],
                    kind="click",
                    intent="save_draft",
                )
            return self._target(
                observation,
                file_control["control_id"],
                kind="upload",
                submission_file_id=observation["allowed_file_ids"][0],
            )
        if "review" in heading:
            if observation["phase"] == "FINAL_SUBMIT":
                button = next(
                    item for item in buttons if "submit" in item["label"].casefold()
                )
                return self._target(
                    observation, button["control_id"], kind="final_submit"
                )
            return self._target(
                observation,
                observation["review_controls"][0]["control_id"],
                kind="review_ready",
            )
        if "receipt" in heading:
            identifiers = {
                item["label"]: item["control_id"]
                for item in observation["review_controls"]
            }
            return {
                "kind": "receipt",
                "control_id": identifiers["Manuscript ID"],
                "status_control_id": identifiers["Submission Status"],
                "observation_id": observation["observation_id"],
            }
        raise AssertionError(f"unexpected synthetic page: {observation['heading']}")


def context_for(server, tmp_path):
    content = b"%PDF-1.4\nuniversal synthetic\n%%EOF\n"
    path = tmp_path / "main.pdf"
    path.write_bytes(content)
    checkpoints = []
    return SimpleNamespace(
        task_id="task-universal",
        portal_url=server.url,
        allowed_hosts=(server.host,),
        login_name="author@example.test",
        secret="classified-secret",
        metadata={
            "title": "Synthetic title",
            "abstract": "Synthetic abstract",
            "keywords": ["alpha", "beta"],
            "article_type": "research",
            "language": "en",
        },
        authors=(
            {
                "position": 1,
                "display_name": "Synthetic Author",
                "is_corresponding": True,
            },
        ),
        declarations={},
        files=(
            SimpleNamespace(
                file_id="file-1",
                purpose="main_manuscript",
                filename="main.pdf",
                path=path,
                size_bytes=len(content),
                sha256=sha256(content).hexdigest(),
            ),
        ),
        checkpoint={"phase": "AUTHENTICATE", "action_count": 0},
        checkpoint_callback=checkpoints.append,
        journal_id="journal-1",
        journal_name="Synthetic Journal",
        portal_id="portal-1",
        manuscript_version_id="version-1",
        session_state=None,
        final_submission_authorized=False,
    )


def test_registry_routes_universal_ai_without_em_config(em_server):
    from app.automation.registry import AdapterRegistry

    portal = SimpleNamespace(
        platform_code="SCHOLARONE",
        adapter_code=None,
        support_status="TESTING",
        adapter_support_status=None,
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        final_url=em_server.url,
        normalized_host=em_server.host,
        adapter_allowed_domains=[em_server.host],
        adapter_capability_config=None,
    )
    universal_adapter = SimpleNamespace()
    registry = AdapterRegistry.from_portal(
        portal,
        enabled=False,
        allow_loopback=True,
        universal_enabled=True,
        universal_factory=lambda bound: universal_adapter,
    )

    assert registry.get("UNIVERSAL_AI", "1.0.0") is universal_adapter


def test_playwright_prepares_multistep_submission_without_em_selectors(
    universal_server, tmp_path
):
    from app.automation.universal_submission import UniversalSubmissionAdapter

    context = context_for(universal_server, tmp_path)
    with ControlledAIBrowser(
        allowed_hosts=(universal_server.host,), headless=True, allow_loopback=True
    ) as browser:
        result = UniversalSubmissionAdapter(
            browser, ScriptedUniversalModel()
        ).prepare(context)

    assert result.checkpoint["draft_id"] == "AI-DRAFT-0001"
    assert universal_server.app.state.submit_count == 0
    assert universal_server.app.state.draft_count == 1
    assert universal_server.app.state.uploads["main.pdf"]
    assert result.summary["title"] == "Synthetic title"


def test_prepare_restores_existing_draft_without_duplicate_upload(
    universal_server, tmp_path
):
    from app.automation.universal_submission import UniversalSubmissionAdapter

    context = context_for(universal_server, tmp_path)
    with ControlledAIBrowser(
        allowed_hosts=(universal_server.host,), headless=True, allow_loopback=True
    ) as browser:
        adapter = UniversalSubmissionAdapter(
            browser, ScriptedUniversalModel(crash_after_save=True)
        )
        with pytest.raises(AdapterExecutionError) as caught:
            adapter.prepare(context)
        assert caught.value.code == "INJECTED_CRASH"
        context.session_state = browser.storage_state()

    with ControlledAIBrowser(
        allowed_hosts=(universal_server.host,), headless=True, allow_loopback=True
    ) as browser:
        result = UniversalSubmissionAdapter(
            browser, ScriptedUniversalModel()
        ).prepare(context)

    assert result.checkpoint["draft_id"] == "AI-DRAFT-0001"
    assert universal_server.app.state.draft_count == 1
    assert universal_server.app.state.uploads["main.pdf"] == [
        universal_server.app.state.uploads["main.pdf"][0]
    ]


class UniversalRecordingAdapter:
    def __init__(self):
        self.context = None

    def prepare(self, context):
        self.context = context
        context.checkpoint_callback(
            {
                "phase": "EDIT_METADATA",
                "action_count": 7,
                "draft_id": "draft-from-callback",
                "payload_hash": "must-not-change",
            }
        )
        return PreparationResult(
            summary={"title": context.metadata["title"]},
            checkpoint={"draft_id": "draft-from-callback"},
            evidence=(
                EvidenceInput(
                    "before_final_submit", "image/png", b"\x89PNG\r\n\x1a\n"
                ),
            ),
        )


class UniversalRegistry:
    def __init__(self, adapter):
        self.adapter = adapter

    def get(self, adapter_code, adapter_version):
        assert adapter_code == "UNIVERSAL_AI"
        assert adapter_version == "1.0.0"
        return self.adapter


def test_worker_builds_universal_context_and_saves_safe_checkpoints(
    db_engine,
    db_session,
    operator,
    submission_records,
    verified_submission_accounts,
    grant_factory,
    version_file_factory,
    fake_keyring,
):
    from app.services.submissions import SubmissionService
    from app.workers.submission_worker import SubmissionWorker

    grant_start_permissions(grant_factory, operator, submission_records.author)
    prepare_material(db_session, submission_records, version_file_factory)
    task = start(db_session, operator, submission_records)
    account = verified_submission_accounts[0]
    fake_keyring.set_password(
        DEFAULT_KEYCHAIN_SERVICE, account.credential_ref, "synthetic-secret"
    )
    adapter = UniversalRecordingAdapter()
    worker = SubmissionWorker(
        db_engine,
        worker_id="universal-worker-test",
        adapter_registry=UniversalRegistry(adapter),
        retry_base_seconds=0,
        retry_jitter_ratio=0,
    )

    assert worker.run_one() is True
    db_session.expire_all()
    saved = db_session.get(type(task), task.id)
    assert saved.task_status == "NEEDS_SUBMISSION_CONFIRMATION"
    assert saved.checkpoint["phase"] == "EDIT_METADATA"
    assert saved.checkpoint["action_count"] == 7
    assert "payload_hash" not in saved.checkpoint
    assert adapter.context.task_id == task.id
    assert adapter.context.final_submission_authorized is False
    frozen_ids = set(
        db_session.scalars(
            select(SubmissionFile.id).where(
                SubmissionFile.submission_task_id == task.id
            )
        ).all()
    )
    assert {item.file_id for item in adapter.context.files} == frozen_ids
    response = SubmissionService(db_session, operator, "response").get(task.submission_id)
    assert response.automation_enabled is True
    assert response.required_declarations == []
