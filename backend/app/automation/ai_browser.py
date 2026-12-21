"""Structured, versioned browser controls for universal AI submission."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from uuid import uuid4

from pydantic import Field
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.automation.adapters import AdapterExecutionError
from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_model import _redact
from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_observation import (
    ObservationSignals,
    detect_signals,
    sanitize_url,
)
from app.automation.trust_domains import host_allowed
from app.schemas.common import InputModel

_AI_OBSERVE_SCRIPT = r"""({observationId, frameIndex}) => {
  const normalize = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const visible = (element) => {
    if (!element || element.disabled) return false;
    const style = window.getComputedStyle(element);
    return style.display !== 'none' && style.visibility !== 'hidden'
      && element.getClientRects().length > 0;
  };
  const labelOf = (element) => {
    if (element.labels && element.labels.length) {
      return normalize(Array.from(element.labels).map((item) => item.innerText).join(' '));
    }
    return normalize(element.getAttribute('aria-label') || element.getAttribute('placeholder')
      || element.getAttribute('title') || element.getAttribute('name')
      || element.value || '') || normalize(element.innerText) || element.id;
  };
  const identify = (element, kind, index) => {
    const id = `f${frameIndex}-${kind}${index}`;
    element.setAttribute('data-ai-observation', observationId);
    element.setAttribute('data-ai-control-id', id);
    return id;
  };
  const controls = Array.from(document.querySelectorAll('input, select, textarea'))
    .filter((element) => (element.getAttribute('type') || '').toLowerCase() !== 'hidden')
    .filter(visible)
    .map((element, index) => {
      const type = (element.getAttribute('type') || element.tagName.toLowerCase()).toLowerCase();
      const files = element.tagName.toLowerCase() === 'input' && type === 'file'
        ? Array.from(element.files || []) : [];
      return {
        control_id: identify(element, 'c', index),
        label: labelOf(element),
        role: element.getAttribute('role') || element.tagName.toLowerCase(),
        input_type: type,
        required: Boolean(element.required)
          || String(element.getAttribute('aria-required') || '').toLowerCase() === 'true',
        checked: Boolean(element.checked),
        filled: ['checkbox', 'radio'].includes(type) ? Boolean(element.checked)
          : files.length > 0 || Boolean(String(element.value || '').trim()),
        options: element.tagName.toLowerCase() === 'select'
          ? Array.from(element.options).map((option) => normalize(option.innerText)) : [],
        disabled: Boolean(element.disabled),
      };
    });
  const buttons = Array.from(document.querySelectorAll(
    'button, input[type=submit], input[type=button], a[role=button]'
  )).filter(visible).map((element, index) => ({
    control_id: identify(element, 'b', index),
    label: labelOf(element),
    enabled: !element.disabled,
  }));
  const reviewControls = Array.from(document.querySelectorAll(
    '[data-ai-review], [data-review], main'
  )).filter((element) => {
    const style = window.getComputedStyle(element);
    return style.display !== 'none' && style.visibility !== 'hidden'
      && element.getClientRects().length > 0;
  }).map((element, index) => ({
    control_id: identify(element, 'r', index),
    label: normalize(element.getAttribute('aria-label') || element.id || 'Review'),
  }));
  const uploaded = [];
  for (const element of Array.from(document.querySelectorAll('input[type=file]'))) {
    for (const file of Array.from(element.files || [])) {
      uploaded.push({
        filename: file.name,
        size_bytes: file.size,
        control_id: element.getAttribute('data-ai-control-id') || '',
      });
    }
  }
  for (const element of Array.from(document.querySelectorAll('[data-uploaded-file]'))) {
    const filename = normalize(element.innerText || element.getAttribute('data-uploaded-file'));
    if (filename) {
      const rawSize = element.getAttribute('data-file-size');
      uploaded.push({
        filename,
        size_bytes: rawSize !== null && /^\d+$/.test(rawSize) ? Number(rawSize) : null,
        sha256: element.getAttribute('data-file-sha256') || null,
        remote_id: element.getAttribute('data-file-id') || null,
        purpose: element.getAttribute('data-file-purpose') || '',
      });
    }
  }
  const errors = Array.from(document.querySelectorAll(
    '[role=alert], .error, .alert, [aria-live=assertive]'
  )).filter((element) => element.getClientRects().length > 0)
    .map((element) => normalize(element.innerText)).filter(Boolean);
  const headings = Array.from(document.querySelectorAll('h1, h2'))
    .map((element) => normalize(element.innerText)).filter(Boolean).slice(0, 3);
  return {controls, buttons, reviewControls, uploaded, errors, heading: headings.join(' ')};
}"""

_CURRENT_LABEL_SCRIPT = r"""element => {
  const normalize = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const tag = element.tagName.toLowerCase();
  if (['button', 'a'].includes(tag)) return normalize(element.innerText) || element.id || '';
  if (element.labels && element.labels.length) {
    return normalize(Array.from(element.labels).map((item) => item.innerText).join(' '));
  }
  return normalize(element.getAttribute('aria-label') || element.getAttribute('placeholder')
    || element.getAttribute('title') || element.getAttribute('name') || element.id
    || element.value || '') || normalize(element.innerText);
}"""

_DRAFT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_DRAFT_PATH = re.compile(r"(?:^|/)draft/([A-Za-z0-9][A-Za-z0-9._-]{0,254})(?:/|$)")


def _normalized(value: str) -> str:
    return " ".join(str(value).split()).casefold()


class SubmissionControl(InputModel):
    control_id: str
    label: str = ""
    role: str = "input"
    input_type: str = ""
    required: bool = False
    checked: bool = False
    filled: bool = False
    options: tuple[str, ...] = ()
    disabled: bool = False


class SubmissionButton(InputModel):
    control_id: str
    label: str = ""
    enabled: bool = True


class ReviewControl(InputModel):
    control_id: str
    label: str = ""


class UploadedFile(InputModel):
    filename: str
    size_bytes: int | None = None
    control_id: str = ""
    sha256: str | None = None
    remote_id: str | None = None
    purpose: str = ""


class DraftReference(InputModel):
    id: str
    url: str = Field(max_length=2048)
    title: str | None = None


class SubmissionObservation(InputModel):
    observation_id: str
    url: str
    title: str = ""
    heading: str = ""
    controls: tuple[SubmissionControl, ...] = ()
    buttons: tuple[SubmissionButton, ...] = ()
    review_controls: tuple[ReviewControl, ...] = ()
    uploaded_files: tuple[UploadedFile, ...] = ()
    errors: tuple[str, ...] = ()
    signals: ObservationSignals = Field(default_factory=ObservationSignals)

    def labels_by_id(self) -> dict[str, str]:
        labels = {}
        for control in self.controls:
            labels[control.control_id] = control.label
        for button in self.buttons:
            labels[button.control_id] = button.label
        for review in self.review_controls:
            labels[review.control_id] = review.label
        return labels


class ControlledAIBrowser(VisibleRegistrationBrowser):
    def __init__(self, *args, allow_loopback: bool = False, **kwargs):
        self.allow_loopback = allow_loopback
        self._ai_observation_id: str | None = None
        self._ai_targets: dict[str, str] = {}
        self._ai_handles: dict[str, tuple[Any, str, str]] = {}
        super().__init__(*args, **kwargs)

    def __enter__(self):
        self._start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def _reset_observation(self) -> None:
        for handle, _label, _kind in self._ai_handles.values():
            try:
                handle.dispose()
            except Exception:
                pass
        self._ai_handles = {}
        self._ai_observation_id = None
        self._ai_targets = {}

    def _track_page_requests(self, page) -> None:
        def request_started(_request):
            self._pending_requests += 1
            self._last_network_activity = time.monotonic()

        def request_finished(_request):
            self._pending_requests = max(0, self._pending_requests - 1)
            self._last_network_activity = time.monotonic()

        page.on("request", request_started)
        page.on("requestfinished", request_finished)
        page.on("requestfailed", request_finished)

    def _recover_failed_page(self) -> None:
        if self._context is not None:
            if self._page is not None:
                try:
                    self._page.close()
                except Exception:
                    pass
            self._page = self._context.new_page()
            self._track_page_requests(self._page)

    def open(self, url):
        self._reset_observation()
        try:
            super().open(url)
        except Exception:
            self._recover_failed_page()
            self._reset_observation()
            raise
        self._reset_observation()

    def _assert_allowed(self, url):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        host_ok = (
            host_allowed(host, self.trust_domains)
            if self.trust_domains
            else host in self.allowed_hosts
        )
        if (
            self.allow_loopback
            and os.environ.get("ENVIRONMENT") == "test"
            and parsed.scheme.lower() == "http"
            and host in {"127.0.0.1", "localhost"}
            and parsed.port is not None
            and parsed.username is None
            and parsed.password is None
            and host_ok
        ):
            return
        super()._assert_allowed(url)

    @staticmethod
    def _error(code: str, message: str) -> AdapterExecutionError:
        return AdapterExecutionError(message, retryable=False, code=code)

    def _capture_handle(self, frame, observation_id: str, control_id: str, label: str, kind: str) -> None:
        handle = frame.locator(
            f'[data-ai-observation="{observation_id}"]'
            f'[data-ai-control-id="{control_id}"]'
        ).element_handle()
        if handle is None:
            raise self._error("STALE_OBSERVATION", "无法固定 AI 控件句柄")
        self._ai_handles[control_id] = (handle, label, kind)

    def observe_submission(self, *, sensitive_values=()) -> SubmissionObservation:
        if self._page is None:
            raise self._error("BROWSER_NOT_OPENED", "浏览器尚未打开")
        self._assert_allowed(self._page.url)
        try:
            self._page.wait_for_load_state("load", timeout=3000)
        except Exception:
            pass
        observation_id = str(uuid4())
        targets: dict[str, str] = {}
        controls: list[SubmissionControl] = []
        buttons: list[SubmissionButton] = []
        review_controls: list[ReviewControl] = []
        uploaded: list[UploadedFile] = []
        errors: list[str] = []
        headings: list[str] = []
        for frame_index, frame in enumerate(self._page.frames):
            try:
                self._assert_allowed(frame.url)
                frame.wait_for_load_state("domcontentloaded", timeout=3000)
                raw = frame.evaluate(
                    _AI_OBSERVE_SCRIPT,
                    {"observationId": observation_id, "frameIndex": frame_index},
                )
            except Exception:
                continue
            frame_path = "" if frame == self._page.main_frame else (frame.name or frame.url)
            for item in raw.get("controls", []):
                control = SubmissionControl(
                    **{
                        **item,
                        "label": _redact(item.get("label", ""), sensitive_values)[:200],
                        "options": tuple(
                            _redact(option, sensitive_values)
                            for option in item.get("options", [])
                        )[:50],
                    }
                )
                controls.append(control)
                targets[control.control_id] = frame_path
                self._capture_handle(
                    frame, observation_id, control.control_id, control.label, "control"
                )
            for item in raw.get("buttons", []):
                button = SubmissionButton(
                    **{
                        **item,
                        "label": _redact(item.get("label", ""), sensitive_values)[:200],
                    }
                )
                buttons.append(button)
                targets[button.control_id] = frame_path
                self._capture_handle(
                    frame, observation_id, button.control_id, button.label, "button"
                )
            for item in raw.get("reviewControls", []):
                review = ReviewControl(**item)
                review_controls.append(review)
                targets[review.control_id] = frame_path
                self._capture_handle(
                    frame, observation_id, review.control_id, review.label, "review"
                )
            uploaded.extend(
                UploadedFile(**item) for item in raw.get("uploaded", [])
            )
            errors.extend(
                _redact(item, sensitive_values)[:500] for item in raw.get("errors", [])
            )
            if raw.get("heading"):
                headings.append(_redact(raw["heading"], sensitive_values)[:500])
        observation = SubmissionObservation(
            observation_id=observation_id,
            url=sanitize_url(self._page.url, sensitive_values=sensitive_values),
            title=_redact(self._page.title(), sensitive_values)[:300],
            heading=" ".join(headings),
            controls=tuple(controls),
            buttons=tuple(buttons),
            review_controls=tuple(review_controls),
            uploaded_files=tuple(uploaded),
            errors=tuple(errors),
            signals=detect_signals(
                " ".join(headings), *errors, controls=controls, buttons=buttons
            ),
        )
        self._ai_observation_id = observation_id
        self._ai_targets = targets
        return observation

    def _ai_locator(self, control_id: str, observation_id: str):
        if observation_id != self._ai_observation_id:
            raise self._error("STALE_OBSERVATION", "AI 观察已过期")
        entry = self._ai_handles.get(control_id)
        if entry is None:
            raise self._error("STALE_OBSERVATION", "AI 控件不属于最新观察")
        handle, observed_label, kind = entry
        try:
            if not handle.is_visible():
                raise self._error("STALE_OBSERVATION", "AI 控件已变化或不可见")
            if kind != "review":
                current_label = handle.evaluate(_CURRENT_LABEL_SCRIPT)
                if _normalized(current_label) != _normalized(observed_label):
                    raise self._error(
                        "CONTROL_SEMANTICS_CHANGED", "AI 控件的当前语义已改变"
                    )
        except AdapterExecutionError:
            raise
        except Exception as exc:
            raise self._error("STALE_OBSERVATION", "AI 控件句柄已失效") from exc
        return handle

    def fill_control(self, control_id: str, observation_id: str, value: str) -> None:
        self._ai_locator(control_id, observation_id).fill(value)

    def select_control(self, control_id: str, observation_id: str, option: str) -> None:
        control = self._ai_locator(control_id, observation_id)
        self._select_option(control, option)

    def set_checked(
        self, control_id: str, observation_id: str, checked: bool
    ) -> None:
        self._ai_locator(control_id, observation_id).set_checked(checked)

    def click_control(self, control_id: str, observation_id: str) -> None:
        control = self._ai_locator(control_id, observation_id)
        expects_navigation = control.evaluate(
            r"""element => {
              const tag = element.tagName.toLowerCase();
              if (tag === 'a') return true;
              if (tag === 'input') return ['submit', 'image'].includes(
                (element.getAttribute('type') || 'submit').toLowerCase()
              );
              return tag === 'button'
                && (element.getAttribute('type') || 'submit').toLowerCase() === 'submit';
            }"""
        )
        if expects_navigation:
            try:
                with self._page.expect_response(
                    lambda response: response.request.resource_type == "document",
                    timeout=5000,
                ) as pending:
                    control.click()
                response = pending.value
                location = response.headers.get("location")
                if location:
                    self._assert_allowed(urljoin(response.url, location))
            except PlaywrightTimeoutError:
                # A rejected form may legitimately render validation without navigation.
                pass
        else:
            control.click()
        self._reset_observation()
        self._settle_navigation()
        try:
            self._page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
        if self.trust_expansion_required_host:
            raise RegistrationAutomationError(
                "TRUST_EXPANSION_REQUIRED",
                f"https://{self.trust_expansion_required_host}/",
            )
        self._assert_allowed(self._page.url)

    def upload_control(
        self, control_id: str, observation_id: str, path: Path
    ) -> None:
        candidate = Path(path)
        if candidate.is_symlink() or not candidate.is_file():
            raise self._error("UPLOAD_PATH_INVALID", "上传路径不是受控普通文件")
        control = self._ai_locator(control_id, observation_id)
        if (control.get_attribute("type") or "").casefold() != "file":
            raise self._error("UPLOAD_CONTROL_INVALID", "上传目标不是文件控件")
        control.set_input_files(str(candidate))

    def text_control(self, control_id: str, observation_id: str) -> str:
        control = self._ai_locator(control_id, observation_id)
        tag = control.evaluate("element => element.tagName.toLowerCase()")
        if tag in {"input", "textarea", "select"}:
            return control.input_value()
        return control.inner_text()

    def review_material(self, control_id: str, observation_id: str) -> dict:
        control = self._ai_locator(control_id, observation_id)
        return control.evaluate(
            r"""element => {
              const normalize = (value) => (value || '').replace(/\s+/g, ' ').trim();
              const authors = Array.from(element.querySelectorAll('[data-ai-author]'))
                .map((item) => normalize(item.innerText)).filter(Boolean);
              const files = Array.from(element.querySelectorAll('[data-ai-file]'))
                .map((item) => normalize(item.innerText)).filter(Boolean);
              return {
                text: element.innerText || '',
                authors: authors.length ? authors : null,
                files: files.length ? files : null,
              };
            }"""
        )

    def screenshot(self) -> bytes:
        if self._page is None:
            raise self._error("BROWSER_NOT_OPENED", "浏览器尚未打开")
        return self._page.screenshot(type="png", full_page=True)

    def storage_state(self) -> dict[str, Any]:
        if self._context is None:
            raise self._error("BROWSER_NOT_OPENED", "浏览器尚未打开")
        state = self._context.storage_state()
        if not isinstance(state, dict):
            raise self._error("SESSION_UNAVAILABLE", "浏览器会话不可用")
        return state

    def restore_session(self, state: dict) -> None:
        if not isinstance(state, dict):
            raise self._error("SESSION_UNAVAILABLE", "浏览器会话格式无效")
        self._start()
        if self._context is not None:
            self._context.close()
        self._context = self._browser.new_context(
            accept_downloads=False,
            ignore_https_errors=False,
            java_script_enabled=True,
            locale=self.locale,
            timezone_id=self.timezone_id,
            viewport={"width": 1280, "height": 800},
            storage_state=state,
        )
        self._context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        self._context.route("**/*", self._guard_request)
        self._page = self._context.new_page()
        self._track_page_requests(self._page)
        self._reset_observation()

    def current_url(self) -> str:
        if self._page is None:
            raise self._error("BROWSER_NOT_OPENED", "浏览器尚未打开")
        return self._page.url

    def draft_reference(self) -> DraftReference | None:
        current = self.current_url()
        parsed = urlsplit(current)
        match = _DRAFT_PATH.search(parsed.path)
        if match:
            draft_id = match.group(1)
            return DraftReference(
                id=draft_id,
                url=urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", "")),
            )
        query = parse_qs(parsed.query)
        for key in ("draft_id", "draftId", "submission_id", "submissionId"):
            candidate = query.get(key, [""])[0]
            if _DRAFT_ID.fullmatch(candidate):
                return DraftReference(
                    id=candidate,
                    url=urlunsplit(
                        (
                            parsed.scheme,
                            parsed.netloc,
                            parsed.path,
                            urlencode({key: candidate}),
                            "",
                        )
                    ),
                )
        return None

    def find_draft_candidates(self, title: str) -> list[DraftReference]:
        if self._page is None:
            return []
        expected = _normalized(title)
        candidates = []
        for frame in self._page.frames:
            try:
                self._assert_allowed(frame.url)
                raw = frame.evaluate(
                    r"""() => Array.from(document.querySelectorAll('a[href*="/draft/"]'))
                      .map((anchor) => ({
                        href: anchor.href,
                        text: (anchor.innerText || '').trim(),
                        title: anchor.getAttribute('data-draft-title'),
                      }))"""
                )
            except Exception:
                continue
            for item in raw:
                absolute = urljoin(frame.url, item.get("href", ""))
                parsed = urlsplit(absolute)
                match = _DRAFT_PATH.search(parsed.path)
                if not match:
                    continue
                try:
                    self._assert_allowed(absolute)
                except Exception:
                    continue
                candidate_title = item.get("title")
                if candidate_title is None:
                    candidate_title = item.get("text", "")
                if expected and candidate_title and expected not in _normalized(candidate_title):
                    continue
                candidates.append(
                    DraftReference(
                        id=match.group(1),
                        url=urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", "")),
                        title=candidate_title or None,
                    )
                )
        unique = {}
        for candidate in candidates:
            unique[(candidate.id, candidate.url)] = candidate
        return list(unique.values())

    def close(self):
        self._reset_observation()
        super().close()
