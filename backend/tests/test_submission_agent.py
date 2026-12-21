from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.automation.adapters import AdapterExecutionError
from app.automation.ai_browser import (
    DraftReference,
    ReviewControl,
    SubmissionButton,
    SubmissionControl,
    SubmissionObservation,
)
from app.automation.registration_observation import ObservationSignals


def control(control_id, label, input_type="text", *, required=True, options=()):
    return SubmissionControl(
        control_id=control_id,
        label=label,
        input_type=input_type,
        required=required,
        options=tuple(options),
    )


def page(
    number,
    heading,
    *,
    controls=(),
    buttons=(),
    reviews=(),
    signals=None,
):
    paths = ["login", "metadata", "authors", "files", "review"]
    suffix = paths[number]
    url = (
        "https://journal.example/login"
        if number == 0
        else f"https://journal.example/draft/DRAFT-0001/{suffix}"
    )
    return SubmissionObservation(
        observation_id=f"obs-{number}",
        url=url,
        heading=heading,
        controls=tuple(controls),
        buttons=tuple(buttons),
        review_controls=tuple(reviews),
        signals=signals or ObservationSignals(),
    )


def pages():
    return [
        page(
            0,
            "Sign In",
            controls=[control("c-user", "Email"), control("c-pass", "Password", "password")],
            buttons=[SubmissionButton(control_id="b-login", label="Sign In")],
        ),
        page(
            1,
            "Metadata",
            controls=[control("c-title", "Title"), control("c-abstract", "Abstract")],
            buttons=[SubmissionButton(control_id="b-next", label="Next")],
        ),
        page(
            2,
            "Authors",
            controls=[
                control("c-author", "Author Name"),
                control("c-corr", "Corresponding Author", "checkbox"),
            ],
            buttons=[SubmissionButton(control_id="b-next", label="Next")],
        ),
        page(
            3,
            "Files",
            controls=[control("c-file", "Manuscript File", "file")],
            buttons=[SubmissionButton(control_id="b-next", label="Next")],
        ),
        page(
            4,
            "Review Submission",
            reviews=[ReviewControl(control_id="r-review", label="Review")],
            buttons=[SubmissionButton(control_id="b-submit", label="Submit Manuscript")],
        ),
    ]


class FakeBrowser:
    def __init__(self, observations, *, review_text=None, with_draft=True):
        self.pages = observations
        self.index = 0
        self.observation_count = 0
        self.opened = []
        self.fills = []
        self.selects = []
        self.checks = []
        self.uploads = []
        self.clicks = []
        self.final_submit_calls = 0
        self.review_text = review_text or (
            "Title: Synthetic title\nAbstract: Synthetic abstract\n"
            "Article Type: research\nKeywords: alpha\nLanguage: en\n"
            "Authors: Synthetic Author\nFiles: main.pdf"
        )
        self.review_authors = ["Synthetic Author"]
        self.review_files = ["main.pdf"]
        self.with_draft = with_draft
        self.restored = None

    def open(self, url):
        self.opened.append(url)
        if "/review" in url:
            self.index = 4
        elif "/files" in url:
            self.index = 3
        elif "/authors" in url:
            self.index = 2
        elif "/metadata" in url:
            self.index = 1
        else:
            self.index = 0

    def observe_submission(self, *, sensitive_values=()):
        self.observation_count += 1
        current = self.pages[self.index]
        return current.model_copy(
            update={"observation_id": f"obs-{self.index}-{self.observation_count}"}
        )

    def fill_control(self, control_id, observation_id, value):
        self.fills.append((control_id, value))

    def select_control(self, control_id, observation_id, option):
        self.selects.append((control_id, option))

    def set_checked(self, control_id, observation_id, checked):
        self.checks.append((control_id, checked))

    def click_control(self, control_id, observation_id):
        self.clicks.append(control_id)
        if control_id == "b-submit":
            self.final_submit_calls += 1
        else:
            self.index = min(self.index + 1, len(self.pages) - 1)

    def upload_control(self, control_id, observation_id, path):
        self.uploads.append((control_id, path))

    def text_control(self, control_id, observation_id):
        return self.review_text

    def review_material(self, control_id, observation_id):
        return {
            "text": self.review_text,
            "authors": self.review_authors,
            "files": self.review_files,
        }

    def screenshot(self):
        return b"\x89PNG\r\n\x1a\n"

    def wait(self, seconds):
        return None

    def restore_session(self, state):
        self.restored = state

    def current_url(self):
        return self.pages[self.index].url

    def draft_reference(self):
        if not self.with_draft or self.index == 0:
            return None
        return DraftReference(id="DRAFT-0001", url=self.current_url())


class ScriptedModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.calls = 0

    def propose(self, observation):
        self.calls += 1
        action = deepcopy(self.actions.pop(0))
        if "control_id" in action:
            action["observation_id"] = observation["observation_id"]
        return action


def preparation_actions():
    return [
        {"kind": "fill", "control_id": "c-user", "field_key": "login_name"},
        {"kind": "fill", "control_id": "c-pass", "field_key": "secret"},
        {"kind": "click", "control_id": "b-login", "intent": "sign_in"},
        {"kind": "fill", "control_id": "c-title", "field_key": "title"},
        {"kind": "fill", "control_id": "c-abstract", "field_key": "abstract"},
        {"kind": "click", "control_id": "b-next", "intent": "next"},
        {"kind": "fill", "control_id": "c-author", "field_key": "author.1.display_name"},
        {
            "kind": "check",
            "control_id": "c-corr",
            "field_key": "author.1.is_corresponding",
            "checked": True,
        },
        {"kind": "click", "control_id": "b-next", "intent": "next"},
        {"kind": "upload", "control_id": "c-file", "submission_file_id": "file-1"},
        {"kind": "click", "control_id": "b-next", "intent": "next"},
        {"kind": "review_ready", "control_id": "r-review"},
    ]


def adapter_context():
    return SimpleNamespace(
        portal_url="https://journal.example/login",
        login_name="author@example.test",
        secret="classified-secret",
        metadata={
            "title": "Synthetic title",
            "abstract": "Synthetic abstract",
            "keywords": ["alpha"],
            "article_type": "research",
            "language": "en",
            "country_code": "CN",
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
                path=Path("/frozen/main.pdf"),
                size_bytes=12,
                sha256="a" * 64,
            ),
        ),
        checkpoint={"phase": "AUTHENTICATE", "action_count": 0},
        journal_id="journal-1",
        journal_name="Synthetic Journal",
        portal_id="portal-1",
        manuscript_version_id="version-1",
        session_state=None,
        final_submission_authorized=False,
    )


def make_agent(browser, model, **overrides):
    from app.automation.submission_agent import SubmissionAgent

    return SubmissionAgent(browser, model, **overrides)


def test_prepare_runs_multistep_flow_without_platform_selectors():
    browser = FakeBrowser(pages())
    result = make_agent(browser, ScriptedModel(preparation_actions())).prepare(
        adapter_context()
    )

    assert result.summary["title"] == "Synthetic title"
    assert result.summary["files"][0]["filename"] == "main.pdf"
    assert result.checkpoint["phase"] == "REVIEW"
    assert result.checkpoint["draft_id"] == "DRAFT-0001"
    assert browser.final_submit_calls == 0
    assert result.evidence[0].kind == "before_final_submit"


def test_unknown_required_value_becomes_data_handoff():
    from app.automation.submission_handoff import SubmissionHandoffRequested

    actions = preparation_actions()
    actions[0]["field_key"] = "unknown_required"
    with pytest.raises(SubmissionHandoffRequested) as caught:
        make_agent(FakeBrowser(pages()), ScriptedModel(actions)).prepare(adapter_context())
    assert caught.value.reason == "DATA_INCOMPLETE"


def test_optional_empty_value_is_not_filled():
    browser = FakeBrowser(pages())
    context = adapter_context()
    context.metadata["abstract"] = ""
    actions = preparation_actions()[:3] + [
        {"kind": "fill", "control_id": "c-title", "field_key": "title"},
        {"kind": "fill", "control_id": "c-abstract", "field_key": "abstract"},
        {"kind": "handoff", "reason": "DATA_INCOMPLETE"},
    ]

    with pytest.raises(AdapterExecutionError):
        make_agent(browser, ScriptedModel(actions)).prepare(context)
    assert "c-title" in [item[0] for item in browser.fills]
    assert "c-abstract" not in [item[0] for item in browser.fills]


def test_ambiguous_select_option_becomes_handoff():
    from app.automation.submission_handoff import SubmissionHandoffRequested

    observations = pages()
    observations[0] = page(
        0,
        "Country",
        controls=[control("c-country", "Country", "select", options=["China", "China"])],
    )
    action = {
        "kind": "select",
        "control_id": "c-country",
        "field_key": "author.1.country_code",
        "option": "China",
    }
    context = adapter_context()
    context.authors[0]["country_code"] = "CN"
    with pytest.raises(SubmissionHandoffRequested) as caught:
        make_agent(FakeBrowser(observations), ScriptedModel([action])).prepare(
            context
        )
    assert caught.value.reason == "AMBIGUOUS_MAPPING"


def test_captcha_and_consent_are_handed_off_before_model_action():
    from app.automation.submission_handoff import SubmissionHandoffRequested

    for signals, reason in (
        (ObservationSignals(captcha=True), "CAPTCHA"),
        (ObservationSignals(mfa=True), "MFA"),
        (ObservationSignals(consent_required=True), "TERMS_NOT_AUTHORIZED"),
    ):
        observations = pages()
        observations[0] = page(0, "Challenge", signals=signals)
        with pytest.raises(SubmissionHandoffRequested) as caught:
            make_agent(FakeBrowser(observations), ScriptedModel([])).prepare(
                adapter_context()
            )
        assert caught.value.reason == reason


def test_step_and_time_limits_fail_closed():
    with pytest.raises(AdapterExecutionError) as caught:
        make_agent(
            FakeBrowser(pages()), ScriptedModel(preparation_actions()), max_steps=1
        ).prepare(adapter_context())
    assert caught.value.code == "AI_STEP_LIMIT"

    with pytest.raises(AdapterExecutionError) as caught:
        make_agent(
            FakeBrowser(pages()),
            ScriptedModel(preparation_actions()),
            timeout_seconds=0,
        ).prepare(adapter_context())
    assert caught.value.code == "AI_TIMEOUT"


def test_review_cannot_complete_without_a_draft_identity():
    browser = FakeBrowser(pages(), with_draft=False)
    with pytest.raises(AdapterExecutionError) as caught:
        make_agent(browser, ScriptedModel(preparation_actions())).prepare(adapter_context())
    assert caught.value.code == "DRAFT_NOT_FOUND"
    assert browser.final_submit_calls == 0


def test_prepare_rejects_final_submit_action_at_review():
    actions = preparation_actions()
    actions[-1] = {"kind": "final_submit", "control_id": "b-submit"}
    browser = FakeBrowser(pages())

    with pytest.raises(AdapterExecutionError) as caught:
        make_agent(browser, ScriptedModel(actions)).prepare(adapter_context())
    assert caught.value.code == "FINAL_SUBMIT_NOT_ALLOWED"
    assert browser.final_submit_calls == 0
