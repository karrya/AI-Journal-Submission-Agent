"""Visible-browser manual recovery: fill known registration fields locally."""

import logging
import threading
import time
from dataclasses import dataclass, replace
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


def login_first_then_prepare(browser, data: RegistrationData) -> ManualLoginResult:
    filled: list[str] = []
    wait = getattr(browser, "wait", None)
    if callable(wait):
        wait(5)
    challenge = _challenge(browser)
    if challenge:
        _bring_to_front(browser)
        return ManualLoginResult("CHALLENGE")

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
        if challenge:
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
        challenge = _challenge(browser)
        if challenge:
            return ManualFillResult(tuple(filled), False, "CHALLENGE")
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
        self._lock = threading.Lock()

    def start(self, task_id: str, engine) -> Literal["STARTED", "FOCUSED"]:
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
