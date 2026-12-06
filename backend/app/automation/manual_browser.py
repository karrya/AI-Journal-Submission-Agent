"""Visible-browser manual recovery: fill known registration fields locally."""

import json
import logging
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.registration_contracts import RegistrationData
from app.automation.registration_data import RegistrationDataProvider
from app.automation.registration_entry import resolve_entry_url
from app.core.errors import AppError
from app.models import (
    Journal,
    JournalSubmissionPortal,
    RegistrationTask,
    utc_now,
)
from app.services.audit import AuditService
from app.services.registration_workflow import RegistrationWorkflowService

logger = logging.getLogger(__name__)

_CONTINUE_LABELS = frozenset(
    {"continue", "next", "continue >>", "continue >", "proceed", "继续", "下一步"}
)
_COOKIE_REJECT_LABELS = frozenset(
    {
        "reject optional cookies",
        "reject all",
        "reject all cookies",
        "only necessary cookies",
        "only essential cookies",
        "reject non-essential cookies",
    }
)
_LOGIN_LABELS = frozenset(
    {"sign in", "log in", "login", "continue", "登录", "继续"}
)
_REGISTER_LABELS = frozenset(
    {"register", "create account", "sign up", "注册"}
)
_LOGIN_ERROR_MARKERS = (
    "does not match",
    "invalid",
    "incorrect",
    "not recognised",
    "not recognized",
    "wrong password",
    "unable to log in",
)
_LOGIN_SUCCESS_MARKERS = (
    "sign out",
    "log out",
    "author main menu",
    "my submissions",
    "dashboard",
    "submission system",
    "退出登录",
    "注销",
)
_REGISTRATION_SUCCESS_MARKERS = (
    "registration complete",
    "registration successful",
    "successfully registered",
    "check your email",
    "verify your email",
    "confirmation email",
    "thank you for registering",
    "account created",
    "pre-registration complete",
)
_CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
)
_CDP_CHALLENGE_MARKERS = (
    "just a moment",
    "performing security verification",
    "checking your browser",
    "verifying you are human",
    "请稍候",
    "正在验证",
    "安全验证",
    "验证您是否为真人",
    "人机验证",
)


@dataclass(frozen=True)
class ManualLoginResult:
    outcome: str
    filled_fields: tuple[str, ...] = ()
    evidence: str | None = None


@dataclass(frozen=True)
class ManualFillResult:
    filled_fields: tuple[str, ...]
    advanced: bool
    stopped_reason: str


def _normalized(value: str) -> str:
    return " ".join(str(value).split()).casefold().replace("_", " ").replace("-", " ")


def _split_name(data: RegistrationData) -> tuple[str, str]:
    given = (data.profile.get("given_name") or "").strip()
    family = (data.profile.get("family_name") or "").strip()
    display = (data.profile.get("display_name") or "").strip()
    if display and given and family and given.casefold() == family.casefold():
        parts = display.split()
        if len(parts) >= 2:
            given, family = parts[0], parts[-1]
    return given or " ", family or " "


def _value_for(control, data: RegistrationData, given: str, family: str):
    input_type = (control.input_type or "").casefold()
    if input_type in {"checkbox", "radio", "submit", "button", "hidden", "file", "image"}:
        return None
    autocomplete = (getattr(control, "autocomplete", None) or "").casefold()
    raw = f"{control.label} {autocomplete}"
    normalized = _normalized(raw)
    if input_type == "password" or "password" in normalized or "密码" in normalized:
        return data.secret
    if (
        input_type == "email"
        or "email" in normalized
        or "邮箱" in normalized
        or "电子邮件" in normalized
        or autocomplete == "email"
    ):
        return data.login_name
    if "username" in normalized or "user name" in normalized:
        return data.login_name
    if (
        "given" in normalized
        or "first name" in normalized
        or "firstname" in normalized
        or normalized == "名"
        or autocomplete == "given-name"
    ):
        return given
    if (
        "family" in normalized
        or "last name" in normalized
        or "lastname" in normalized
        or "surname" in normalized
        or normalized == "姓"
        or autocomplete == "family-name"
    ):
        return family
    if "institution" in normalized:
        return data.profile.get("institution_name") or None
    if "department" in normalized:
        return data.profile.get("department") or None
    if "position" in normalized:
        return data.profile.get("position_title") or None
    if "city" in normalized:
        return data.profile.get("city") or None
    if "postal" in normalized or "zip" in normalized:
        return data.profile.get("postal_code") or None
    return None


def _continue_button(observation):
    matches = [
        button
        for button in observation.buttons
        if button.enabled and _normalized(button.label) in _CONTINUE_LABELS
    ]
    return matches[0] if len(matches) == 1 else None


def _cookie_reject_button(observation):
    matches = [
        button
        for button in observation.buttons
        if button.enabled and _normalized(button.label) in _COOKIE_REJECT_LABELS
    ]
    return matches[0] if matches else None


def _button_matching(observation, labels):
    matches = [
        button
        for button in observation.buttons
        if button.enabled and _normalized(button.label) in labels
    ]
    return matches[0] if len(matches) == 1 else None


def _page_text(browser) -> str:
    body_text = getattr(browser, "body_text", None)
    if not callable(body_text):
        return ""
    try:
        return str(body_text() or "").casefold()
    except Exception:
        return ""


def _login_success(observation, text: str) -> bool:
    if any(marker in text for marker in _LOGIN_ERROR_MARKERS):
        return False
    if any(marker in text for marker in _LOGIN_SUCCESS_MARKERS):
        return True
    url = (observation.url or "").casefold()
    return (
        "password" not in url
        and "login" not in url
        and any(token in url for token in ("submission", "author", "dashboard"))
    )


def _try_password_login(browser, data, observation, filled):
    password_controls = [
        control
        for control in observation.controls
        if (control.input_type or "").casefold() == "password"
    ]
    login_button = _button_matching(observation, _LOGIN_LABELS)
    if not password_controls or login_button is None:
        return None
    for control in password_controls:
        _fill(browser, control.label, data.secret, control.frame_path)
        filled.append(control.label)
    browser.click([login_button.label], frame_path=login_button.frame_path)
    browser.wait(4)
    after_login = browser.observe_structured(
        sensitive_values=(data.login_name, data.secret)
    )
    text = _page_text(browser)
    if any(marker in text for marker in _LOGIN_ERROR_MARKERS):
        return ManualLoginResult("LOGIN_FAILED", tuple(filled))
    if _login_success(after_login, text):
        host = (urlsplit(after_login.url).hostname or "").lower()
        return ManualLoginResult(
            "LOGGED_IN", tuple(filled), f"existing-account:{host}"
        )
    return ManualLoginResult("LOGIN_UNKNOWN", tuple(filled))


def _bring_to_front(browser) -> None:
    front = getattr(browser, "bring_to_front", None)
    if callable(front):
        try:
            front()
        except Exception:
            pass


def _has_fillable_form(observation) -> bool:
    for control in observation.controls:
        if control.disabled:
            continue
        input_type = (control.input_type or "").casefold()
        if input_type in {
            "hidden",
            "checkbox",
            "radio",
            "submit",
            "button",
            "file",
            "image",
        }:
            continue
        normalized = _normalized(control.label)
        if input_type in {"email", "password", "text", "tel", "number"}:
            return True
        if any(
            token in normalized
            for token in (
                "email",
                "邮箱",
                "password",
                "密码",
                "验证码",
                "given",
                "family",
                "姓名",
            )
        ):
            return True
    return False


def login_first_then_prepare(browser, data: RegistrationData) -> ManualLoginResult:
    filled: list[str] = []
    wait = getattr(browser, "wait", None)
    if callable(wait):
        wait(5)

    observation = browser.observe_structured(
        sensitive_values=(data.login_name, data.secret)
    )
    cookie_button = _cookie_reject_button(observation)
    if cookie_button is not None:
        browser.click([cookie_button.label], frame_path=cookie_button.frame_path)
        browser.wait(1)
        observation = browser.observe_structured(
            sensitive_values=(data.login_name, data.secret)
        )

    challenge = _challenge(browser)
    if challenge and not _has_fillable_form(observation):
        _bring_to_front(browser)
        return ManualLoginResult("CHALLENGE")

    email_control = next(
        (
            control
            for control in observation.controls
            if (control.input_type or "").casefold() == "email"
            or "email" in _normalized(control.label)
            or "邮箱" in _normalized(control.label)
            or "电子邮件" in _normalized(control.label)
        ),
        None,
    )
    if email_control is not None:
        _fill(browser, email_control.label, data.login_name, email_control.frame_path)
        filled.append(email_control.label)

    login_result = _try_password_login(browser, data, observation, filled)
    if login_result is not None:
        return login_result

    continue_button = _continue_button(observation)
    if email_control is not None and continue_button is not None:
        browser.click(
            [continue_button.label], frame_path=continue_button.frame_path
        )
        browser.wait(3)
        observation = browser.observe_structured(
            sensitive_values=(data.login_name, data.secret)
        )
        challenge = _challenge(browser)
        if challenge and not _has_fillable_form(observation):
            _bring_to_front(browser)
            return ManualLoginResult("CHALLENGE", tuple(filled))
        login_result = _try_password_login(browser, data, observation, filled)
        if login_result is not None:
            return login_result

    register_button = _button_matching(observation, _REGISTER_LABELS)
    password_controls = [
        control
        for control in observation.controls
        if (control.input_type or "").casefold() == "password"
    ]
    if register_button is not None or password_controls:
        result = fill_registration_page(browser, data)
        return ManualLoginResult(
            "REGISTRATION_FORM_READY",
            (*filled, *result.filled_fields),
        )

    return ManualLoginResult("NO_ACTION", tuple(filled))


def _challenge(browser) -> str | None:
    challenge = getattr(browser, "challenge_kind", None)
    if callable(challenge):
        return challenge(prefer_email=True)
    return getattr(browser, "intervene_on", None)


def _fill(browser, label: str, value: str, frame_path: str) -> None:
    fill_manual = getattr(browser, "fill_manual", None)
    if callable(fill_manual):
        fill_manual([label], value, frame_path=frame_path)
    else:
        browser.fill([label], value, frame_path=frame_path)


def fill_registration_page(
    browser,
    data: RegistrationData,
    *,
    max_steps: int = 2,
) -> ManualFillResult:
    given, family = _split_name(data)
    filled: list[str] = []
    for step in range(max_steps):
        observation = browser.observe_structured(
            sensitive_values=(data.login_name, data.secret)
        )
        cookie_button = _cookie_reject_button(observation)
        if cookie_button is not None:
            browser.click(
                [cookie_button.label], frame_path=cookie_button.frame_path
            )
            browser.wait(1)
            observation = browser.observe_structured(
                sensitive_values=(data.login_name, data.secret)
            )
        challenge = _challenge(browser)
        if challenge and not _has_fillable_form(observation):
            return ManualFillResult(tuple(filled), False, "CHALLENGE")
        step_filled: list[str] = []
        required_unmapped = []
        for control in observation.controls:
            value = _value_for(control, data, given, family)
            if value is not None:
                _fill(browser, control.label, value, control.frame_path)
                step_filled.append(control.label)
            elif control.required and (control.input_type or "").casefold() not in {
                "checkbox",
                "radio",
                "hidden",
            }:
                required_unmapped.append(control.label)
        filled.extend(step_filled)
        if not step_filled:
            return ManualFillResult(tuple(filled), False, "NO_FILLABLE_FIELDS")
        button = _continue_button(observation)
        if button is None:
            return ManualFillResult(tuple(filled), False, "FILLED")
        if required_unmapped:
            return ManualFillResult(
                tuple(filled), False, "REQUIRED_UNKNOWN_FIELDS"
            )
        if step + 1 >= max_steps:
            break
        browser.click([button.label], frame_path=button.frame_path)
        browser.wait(2)
    return ManualFillResult(tuple(filled), True, "FILLED")


def _manual_entry_url(portal, journal) -> tuple[str, str, tuple[str, ...]]:
    return resolve_entry_url(portal, journal)


def _registration_success(browser) -> bool:
    text = _page_text(browser)
    if any(marker in text for marker in _REGISTRATION_SUCCESS_MARKERS):
        return True
    try:
        observation = browser.observe_structured()
    except Exception:
        return False
    url = (observation.url or "").casefold()
    return ("/confirm" in url or "success" in url) and "register" not in url


_REGISTERABLE_STATUSES = frozenset(
    {"NEEDS_MANUAL_REVIEW", "SUBMISSION_UNKNOWN", "PROCESSING"}
)


def mark_task_registered(
    engine,
    task_id: str,
    evidence: str,
    *,
    already_registered: bool = False,
) -> bool:
    with Session(bind=engine, expire_on_commit=False) as session:
        task = session.get(RegistrationTask, task_id)
        if task is None or task.task_status not in _REGISTERABLE_STATUSES:
            return False
        reason = "ALREADY_REGISTERED" if already_registered else "COMPLETED"
        workflow = RegistrationWorkflowService()
        try:
            workflow.mark_registered(
                task,
                actor_id="manual-browser",
                evidence_ref=evidence,
                reason=reason,
            )
        except AppError:
            return False
        now = utc_now()
        task.completed_at = now
        task.retryable = False
        task.worker_id = None
        task.lease_expires_at = None
        task.available_at = None
        task.error_code = None
        task.error_message = None
        task.last_activity_at = now
        AuditService(session).record(
            actor_user_id=None,
            actor_type="system",
            category="business",
            action="registration.task.manual_browser_registered",
            target_type="registration_task",
            target_id=task.id,
            author_id=task.author_id,
            request_id=task.id,
            result="success",
            after={
                "task_status": "REGISTERED",
                "current_step": reason,
                "evidence_recorded": True,
                "already_registered": already_registered,
            },
            allowed_fields={
                "task_status",
                "current_step",
                "evidence_recorded",
                "already_registered",
            },
        )
        session.commit()
        return True


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _cdp_json(port: int, path: str):
    with urllib.request.urlopen(
        f"http://127.0.0.1:{port}{path}", timeout=2
    ) as response:
        return json.loads(response.read().decode("utf-8"))


def _cdp_challenge_title(title: str) -> bool:
    normalized = (title or "").strip().lower()
    return (
        any(marker in normalized for marker in _CDP_CHALLENGE_MARKERS)
        or normalized.startswith("loading http")
    )


def _chrome_binary() -> str | None:
    for candidate in _CHROME_CANDIDATES:
        if candidate.startswith("/") and not Path(candidate).exists():
            continue
        return candidate
    return None


def _launch_debug_chrome(url: str):
    binary = _chrome_binary()
    if binary is None:
        raise RuntimeError("未找到 Google Chrome")
    port = _free_port()
    profile = tempfile.mkdtemp(prefix="wiley-cdp-")
    process = subprocess.Popen(
        [
            binary,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            _cdp_json(port, "/json/version")
            return process, port, profile
        except Exception:
            time.sleep(0.5)
    process.terminate()
    raise RuntimeError("Chrome 调试端口未就绪")


def _cdp_page(port: int) -> dict | None:
    tabs = _cdp_json(port, "/json/list")
    return next(
        (item for item in tabs if item.get("type") == "page"), None
    )


class ManualRegistrationBrowserLauncher:
    def __init__(
        self,
        *,
        browser_factory=VisibleRegistrationBrowser,
        provider=None,
        keepalive_seconds: int = 1800,
    ):
        self.browser_factory = browser_factory
        self.provider = provider or RegistrationDataProvider()
        self.keepalive_seconds = keepalive_seconds
        self._sessions: dict[str, tuple[Any | None, threading.Thread]] = {}
        self._cdp_sessions: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start(
        self,
        task_id: str,
        engine,
        *,
        mode: Literal["playwright", "cdp"] = "playwright",
    ) -> Literal["STARTED", "FOCUSED", "CDP_STARTED"]:
        if mode == "cdp":
            return self._start_cdp(task_id, engine)
        task_id = str(task_id)
        with self._lock:
            existing = self._sessions.get(task_id)
            if existing is not None and existing[1].is_alive():
                browser = existing[0]
                if browser is not None:
                    try:
                        browser.bring_to_front()
                    except Exception:
                        pass
                return "FOCUSED"
            thread = threading.Thread(
                target=self._run,
                args=(task_id, engine),
                name=f"manual-browser-{task_id}",
                daemon=True,
            )
            self._sessions[task_id] = (None, thread)
            thread.start()
            return "STARTED"

    def _start_cdp(self, task_id: str, engine) -> Literal["CDP_STARTED"]:
        task_id = str(task_id)
        with self._lock:
            existing = self._cdp_sessions.get(task_id)
            if existing is not None and existing["thread"].is_alive():
                return "CDP_STARTED"
            thread = threading.Thread(
                target=self._run_cdp,
                args=(task_id, engine),
                name=f"cdp-browser-{task_id}",
                daemon=True,
            )
            self._cdp_sessions[task_id] = {"thread": thread}
            thread.start()
            return "CDP_STARTED"

    def _run_cdp(self, task_id: str, engine) -> None:
        browser = None
        process = None
        try:
            with Session(bind=engine, expire_on_commit=False) as session:
                task = session.get(RegistrationTask, task_id)
                if task is None:
                    return
                portal = session.get(JournalSubmissionPortal, task.portal_id)
                journal = (
                    session.get(Journal, task.journal_id)
                    if task.journal_id
                    else None
                )
                if portal is None:
                    return
                data = self.provider.load(task, session)
                url, host, trust = _manual_entry_url(portal, journal)
                data = replace(
                    data,
                    portal_url=url,
                    allowed_hosts=(host,),
                    trust_domains=trust,
                    email_trust_domains=trust,
                )
            process, port, profile = _launch_debug_chrome(url)
            logger.info(
                "cdp chrome opened task=%s port=%s profile=%s",
                task_id,
                port,
                profile,
            )
            deadline = time.time() + 600
            seen_challenge = False
            last_title = None
            while time.time() < deadline:
                try:
                    page = _cdp_page(port)
                except Exception:
                    page = None
                title = page.get("title", "") if page else ""
                page_url = page.get("url", "") if page else ""
                if title != last_title:
                    logger.info(
                        "cdp verification task=%s title=%r url=%s",
                        task_id,
                        title,
                        page_url.split("?")[0],
                    )
                    last_title = title
                if _cdp_challenge_title(title):
                    seen_challenge = True
                if seen_challenge and page and not _cdp_challenge_title(title):
                    break
                if (
                    not seen_challenge
                    and page
                    and time.time() > deadline - 570
                    and not _cdp_challenge_title(title)
                    and (
                        "login" in page_url.lower()
                        or "sign in" in title.lower()
                    )
                ):
                    break
                time.sleep(3)
            else:
                logger.warning("cdp verification timeout task=%s", task_id)
                process.terminate()
                return

            logger.info("cdp verification cleared task=%s", task_id)
            browser = self.browser_factory(
                cdp_url=f"http://127.0.0.1:{port}",
                allowed_hosts=(host,),
                trust_domains=trust,
                headless=False,
            )
            browser.attach()
            self._drive_attached_browser(task_id, engine, browser, data, host)
        except Exception as exc:
            logger.warning(
                "cdp browser failed task=%s error=%s",
                task_id,
                type(exc).__name__,
            )
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
            with self._lock:
                self._cdp_sessions.pop(task_id, None)

    def _drive_attached_browser(self, task_id, engine, browser, data, host):
        last_url = None
        monitor_registration = False
        registered = False
        deadline = time.time() + self.keepalive_seconds
        while time.time() < deadline and not browser.is_closed():
            try:
                page = browser._page
                current_url = page.url
            except Exception:
                break
            if current_url != last_url:
                last_url = current_url
                result = login_first_then_prepare(browser, data)
                logger.info(
                    "cdp attach task=%s url=%s outcome=%s filled=%s",
                    task_id,
                    current_url.split("?")[0],
                    result.outcome,
                    result.filled_fields,
                )
                if (
                    result.outcome == "LOGGED_IN"
                    and result.evidence
                    and not registered
                ):
                    mark_task_registered(
                        engine,
                        task_id,
                        result.evidence,
                        already_registered=True,
                    )
                    registered = True
                elif result.outcome == "REGISTRATION_FORM_READY":
                    monitor_registration = True
                elif result.outcome == "NO_ACTION" and not registered:
                    text = browser.body_text().lower()
                    if any(
                        marker in text
                        for marker in (
                            "dashboard",
                            "sign out",
                            "log out",
                            "退出登录",
                            "my submissions",
                            "start submission",
                        )
                    ):
                        mark_task_registered(
                            engine,
                            task_id,
                            f"existing-account:{host}",
                            already_registered=True,
                        )
                        registered = True
                browser.bring_to_front()
            if (
                monitor_registration
                and not registered
                and _registration_success(browser)
            ):
                mark_task_registered(
                    engine, task_id, f"registration:{host}"
                )
                monitor_registration = False
                registered = True
            time.sleep(3)

    def _run(self, task_id: str, engine) -> None:
        browser = None
        try:
            with Session(bind=engine, expire_on_commit=False) as session:
                task = session.get(RegistrationTask, task_id)
                if task is None:
                    return
                portal = session.get(JournalSubmissionPortal, task.portal_id)
                journal = (
                    session.get(Journal, task.journal_id)
                    if task.journal_id
                    else None
                )
                if portal is None:
                    return
                data = self.provider.load(task, session)
                url, host, trust = _manual_entry_url(portal, journal)
                data = replace(
                    data,
                    portal_url=url,
                    allowed_hosts=(host,),
                    trust_domains=trust,
                    email_trust_domains=trust,
                )
                browser = self.browser_factory(
                    allowed_hosts=(host,),
                    trust_domains=trust,
                    headless=False,
                )
                with self._lock:
                    self._sessions[task_id] = (
                        browser,
                        threading.current_thread(),
                    )
                browser.open(url)
                result = login_first_then_prepare(browser, data)
                logger.info(
                    "manual browser task=%s outcome=%s filled=%s",
                    task_id,
                    result.outcome,
                    result.filled_fields,
                )
                browser.bring_to_front()
                registered_marked = False
                if result.outcome == "LOGGED_IN" and result.evidence:
                    mark_task_registered(
                        engine,
                        task_id,
                        result.evidence,
                        already_registered=True,
                    )
                    registered_marked = True
                monitor_registration = (
                    result.outcome == "REGISTRATION_FORM_READY"
                )
                challenge_pending = result.outcome == "CHALLENGE"
            deadline = time.time() + self.keepalive_seconds
            while time.time() < deadline:
                if browser.is_closed():
                    break
                if challenge_pending:
                    if _challenge(browser) is None:
                        followup = login_first_then_prepare(browser, data)
                        browser.bring_to_front()
                        challenge_pending = followup.outcome == "CHALLENGE"
                        if (
                            not registered_marked
                            and followup.outcome == "LOGGED_IN"
                            and followup.evidence
                        ):
                            mark_task_registered(
                                engine,
                                task_id,
                                followup.evidence,
                                already_registered=True,
                            )
                            registered_marked = True
                        elif followup.outcome == "REGISTRATION_FORM_READY":
                            monitor_registration = True
                    time.sleep(2)
                    continue
                if monitor_registration and _registration_success(browser):
                    try:
                        final_url = browser.observe_structured().url
                        final_host = (urlsplit(final_url).hostname or "").lower()
                    except Exception:
                        final_host = ""
                    mark_task_registered(
                        engine, task_id, f"registration:{final_host}"
                    )
                    monitor_registration = False
                    registered_marked = True
                time.sleep(2)
        except Exception as exc:
            logger.warning(
                "manual browser failed task=%s error=%s", task_id, type(exc).__name__
            )
        finally:
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
            with self._lock:
                self._sessions.pop(task_id, None)


manual_browser_launcher = ManualRegistrationBrowserLauncher()
