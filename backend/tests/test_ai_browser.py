import socket
import threading
import time
from types import SimpleNamespace

import pytest
import uvicorn
from playwright.sync_api import Error as PlaywrightError

from app.automation.adapters import AdapterExecutionError
from app.automation.registration_contracts import RegistrationAutomationError
from ai_browser_simulator import create_ai_browser_app


@pytest.fixture
def ai_server():
    app = create_ai_browser_app()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    host, port = listener.getsockname()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        access_log=False,
        log_level="error",
        lifespan="off",
        ws="none",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [listener]}, daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    if not server.started:
        listener.close()
        raise RuntimeError("AI browser simulator did not start")
    origin = f"http://{host}:{port}"
    try:
        yield SimpleNamespace(app=app, host=host, port=port, origin=origin, url=origin)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def controlled_browser(host):
    from app.automation.ai_browser import ControlledAIBrowser

    return ControlledAIBrowser(
        allowed_hosts=(host,),
        headless=True,
        allow_loopback=True,
        min_action_delay=0,
        max_action_delay=0,
    )


def test_observation_targets_controls_and_rejects_stale_id(ai_server):
    with controlled_browser(ai_server.host) as browser:
        browser.open(ai_server.url)
        first = browser.observe_submission()
        title = next(c for c in first.controls if c.label == "Manuscript Title")
        browser.fill_control(title.control_id, first.observation_id, "Synthetic title")
        assert browser.text_control(title.control_id, first.observation_id) == "Synthetic title"

        browser.open(ai_server.url)
        with pytest.raises(AdapterExecutionError) as caught:
            browser.fill_control(title.control_id, first.observation_id, "stale")
        assert caught.value.code == "STALE_OBSERVATION"


def test_observation_and_actions_include_same_origin_iframe(ai_server):
    with controlled_browser(ai_server.host) as browser:
        browser.open(ai_server.url)
        observation = browser.observe_submission()
        frame_control = next(
            item for item in observation.controls if item.label == "Frame Keyword"
        )
        browser.fill_control(
            frame_control.control_id, observation.observation_id, "frame value"
        )

        assert browser.text_control(
            frame_control.control_id, observation.observation_id
        ) == "frame value"


def test_upload_uses_file_control_and_observes_actual_file(ai_server, tmp_path):
    source = tmp_path / "main.pdf"
    source.write_bytes(b"%PDF-1.4\nsynthetic\n%%EOF\n")
    with controlled_browser(ai_server.host) as browser:
        browser.open(ai_server.url)
        observation = browser.observe_submission()
        upload = next(item for item in observation.controls if item.input_type == "file")
        browser.upload_control(upload.control_id, observation.observation_id, source)
        uploaded = browser.observe_submission()

        assert [item.filename for item in uploaded.uploaded_files] == ["main.pdf"]
        title = next(item for item in uploaded.controls if item.label == "Manuscript Title")
        with pytest.raises(AdapterExecutionError) as caught:
            browser.upload_control(title.control_id, uploaded.observation_id, source)
        assert caught.value.code == "UPLOAD_CONTROL_INVALID"


def test_upload_rejects_symlink(ai_server, tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"synthetic")
    link = tmp_path / "linked.pdf"
    link.symlink_to(source)
    with controlled_browser(ai_server.host) as browser:
        browser.open(ai_server.url)
        observation = browser.observe_submission()
        upload = next(item for item in observation.controls if item.input_type == "file")

        with pytest.raises(AdapterExecutionError) as caught:
            browser.upload_control(upload.control_id, observation.observation_id, link)
        assert caught.value.code == "UPLOAD_PATH_INVALID"


def test_unapproved_navigation_and_iframe_are_not_used(ai_server):
    with controlled_browser(ai_server.host) as browser:
        with pytest.raises((RegistrationAutomationError, PlaywrightError)):
            browser.open(f"{ai_server.origin}/redirect")
        assert "unapproved" not in browser.current_url()

        browser.open(f"{ai_server.origin}/cross-origin")
        observation = browser.observe_submission()
        assert all("unapproved" not in item.label for item in observation.controls)


def test_screenshot_session_and_safe_draft_references(ai_server):
    with controlled_browser(ai_server.host) as browser:
        browser.open(f"{ai_server.origin}/draft/AI-DRAFT-0001?token=secret")
        observation = browser.observe_submission()
        review = observation.review_controls[0]
        assert "Review: Synthetic title" in browser.text_control(
            review.control_id, observation.observation_id
        )
        assert browser.screenshot().startswith(b"\x89PNG\r\n\x1a\n")
        state = browser.storage_state()
        assert isinstance(state, dict)
        assert isinstance(state["cookies"], list)

        draft = browser.draft_reference()
        assert draft.id == "AI-DRAFT-0001"
        assert "token" not in draft.url

        browser.open(f"{ai_server.origin}/start?draft_id=QUERY-1&token=secret")
        query_draft = browser.draft_reference()
        assert query_draft.id == "QUERY-1"
        assert "token" not in query_draft.url

        browser.restore_session(state)
        assert browser.storage_state() == state


def test_observed_control_label_cannot_be_mutated_before_click(ai_server):
    with controlled_browser(ai_server.host) as browser:
        browser.open(ai_server.url)
        observation = browser.observe_submission()
        button = next(item for item in observation.buttons if item.label == "Continue")
        browser._page.evaluate(
            "document.getElementById('continue').innerText = 'Submit Manuscript'"
        )

        with pytest.raises(AdapterExecutionError) as caught:
            browser.click_control(button.control_id, observation.observation_id)
        assert caught.value.code == "CONTROL_SEMANTICS_CHANGED"


def test_failed_open_keeps_context_network_guard_for_later_form(ai_server):
    with controlled_browser(ai_server.host) as browser:
        with pytest.raises((RegistrationAutomationError, PlaywrightError)):
            browser.open(f"{ai_server.origin}/redirect")
        browser.open(f"{ai_server.origin}/form")
        observation = browser.observe_submission()
        button = next(item for item in observation.buttons if item.label == "Sign In")

        with pytest.raises((RegistrationAutomationError, PlaywrightError)):
            browser.click_control(button.control_id, observation.observation_id)
        assert "unapproved" not in browser.current_url()
