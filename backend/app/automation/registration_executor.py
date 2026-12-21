from dataclasses import replace
from uuid import uuid4

from app.automation.registration_browser import VisibleRegistrationBrowser
from app.automation.manual_browser import manual_browser_launcher
from app.automation.registration_checkpoint import load_automation_checkpoint
from app.automation.registration_contracts import (
    RegistrationAutomationError,
    RegistrationReceipt,
    registration_handoff,
)
from app.automation.registration_entry import resolve_entry_url
from app.models import Journal, JournalSubmissionPortal
from app.workers.registration_worker import (
    RegistrationExecutionError,
    RegistrationExecutionResult,
    TaskCancelled,
    TaskLeaseLost,
)


_NONRESUMABLE_HANDOFF_STEPS = frozenset(
    {
        "HANDOFF_ROBOTS",
        "HANDOFF_ADAPTER_NOT_REGISTERED",
        "HANDOFF_SESSION_EXPIRED",
        "HANDOFF_SUBMISSION_UNKNOWN",
        "HANDOFF_PREFLIGHT",
        "HANDOFF_MANUAL_REVIEW",
    }
)


class RegistrationAutomationExecutor:
    def __init__(
        self,
        *,
        preflight,
        provider,
        adapters,
        browser_factory=VisibleRegistrationBrowser,
        url_checker=None,
        ai_adapter=None,
        browser_locale="en-US",
        browser_timezone=None,
        proxy_url=None,
        generic_ai_enabled=False,
        manual_cdp_fallback=False,
    ):
        self.preflight = preflight
        self.provider = provider
        self.adapters = adapters
        self.browser_factory = browser_factory
        self.url_checker = url_checker
        self.ai_adapter = ai_adapter
        self.browser_locale = browser_locale
        self.browser_timezone = browser_timezone
        self.proxy_url = proxy_url
        self.generic_ai_enabled = generic_ai_enabled
        self.manual_cdp_fallback = manual_cdp_fallback
        self._handoffs = {}
        self._handoff_tasks = {}

    def _close_stale_task_handoffs(self, task_id):
        for handoff_id, entry in list(self._handoffs.items()):
            if self._handoff_tasks.get(handoff_id) != str(task_id):
                continue
            self._handoffs.pop(handoff_id, None)
            self._handoff_tasks.pop(handoff_id, None)
            try:
                entry[0].close()
            except Exception:
                pass

    def execute(self, task, session, checkpoint_callback):
        portal = session.get(JournalSubmissionPortal, task.portal_id)
        try:
            data = self.provider.load(task, session)
            generic_ai_available = (
                self.generic_ai_enabled
                and getattr(self.preflight, "ai_adapter", None) is not None
            )
            if (
                portal is not None
                and getattr(portal, "automation_mode", None) == "MANUAL_ONLY"
                and self.manual_cdp_fallback
                and not generic_ai_available
                and getattr(task, "last_external_action", None)
                not in {"SUBMITTING", "SUBMISSION_UNKNOWN"}
            ):
                get_bind = getattr(session, "get_bind", None)
                if callable(get_bind):
                    try:
                        manual_browser_launcher.start(
                            task.id, get_bind(), mode="cdp"
                        )
                    except Exception:
                        pass
                    else:
                        receipt = registration_handoff(
                            "HANDOFF_CAPTCHA", data.portal_url
                        )
                        return RegistrationExecutionResult(
                            receipt.status, receipt.checkpoint
                        )
            if (
                portal is not None
                and getattr(portal, "automation_mode", None) == "MANUAL_ONLY"
                and self.generic_ai_enabled
            ):
                journal = (
                    session.get(Journal, task.journal_id)
                    if task.journal_id
                    else None
                )
                url, host, trust = resolve_entry_url(portal, journal)
                data = replace(
                    data,
                    portal_url=url,
                    allowed_hosts=(host,),
                    trust_domains=trust,
                    email_trust_domains=trust,
                )
            if data.publisher_code:
                decision = self.preflight.evaluate(portal, data.publisher_code)
            else:
                decision = self.preflight.evaluate(portal)
        except RegistrationAutomationError as exc:
            if exc.retryable:
                raise RegistrationExecutionError(
                    str(exc), retryable=True, code=exc.code
                ) from exc
            step = {
                "ADAPTER_NOT_REGISTERED": "HANDOFF_ADAPTER_NOT_REGISTERED",
                "REGISTRATION_DATA_INCOMPLETE": "HANDOFF_DATA_INCOMPLETE",
            }.get(exc.code, "HANDOFF_PREFLIGHT")
            return registration_handoff(step, portal.final_url)
        if isinstance(decision, RegistrationReceipt):
            return RegistrationExecutionResult(decision.status, decision.checkpoint)

        checkpoint_state = load_automation_checkpoint(data.checkpoint)
        persisted_phase = checkpoint_state.phase
        handoff_id = task.browser_handoff_id
        if handoff_id and handoff_id not in self._handoffs:
            if (
                generic_ai_available
                and portal is not None
                and getattr(portal, "automation_mode", None) == "MANUAL_ONLY"
                and getattr(task, "last_external_action", None)
                not in {"SUBMITTING", "SUBMISSION_UNKNOWN"}
            ):
                handoff_id = None
                checkpoint_callback({"browser_handoff_id": None})
            else:
                return registration_handoff("HANDOFF_SESSION_EXPIRED", data.portal_url)
        if handoff_id is None:
            self._close_stale_task_handoffs(task.id)
        browser = None
        try:
            if handoff_id in self._handoffs:
                retained_browser = self._handoffs[handoff_id][0]
                is_closed = getattr(retained_browser, "is_closed", None)
                try:
                    closed = bool(is_closed()) if callable(is_closed) else False
                except Exception:
                    closed = False
                if closed:
                    self._handoffs.pop(handoff_id, None)
                    return registration_handoff(
                        "HANDOFF_SESSION_EXPIRED", data.portal_url
                    )
                browser = retained_browser
            else:
                browser = self.browser_factory(
                    allowed_hosts=data.allowed_hosts,
                    trust_domains=data.trust_domains,
                    headless=False,
                    url_checker=self.url_checker,
                    locale=self.browser_locale,
                    timezone_id=self.browser_timezone,
                    proxy_url=self.proxy_url,
                    allow_robots_denied=(
                        decision is getattr(self.preflight, "ai_adapter", None)
                    ),
                )
            if handoff_id in self._handoffs:
                if (
                    persisted_phase in {"SUBMITTED", "EMAIL_VERIFIED"}
                    and getattr(browser, "stage", "") in {"", "OPENED"}
                ):
                    browser.stage = "SUBMITTED_PENDING_RESULT"
                receipt = decision.resume(data, browser, checkpoint_callback)
            else:
                receipt = decision.execute(data, browser, checkpoint_callback)
        except (TaskCancelled, TaskLeaseLost):
            if browser is not None:
                browser.close()
            self._handoffs.pop(handoff_id, None)
            raise
        except RegistrationAutomationError as exc:
            if exc.code == "TRUST_EXPANSION_REQUIRED":
                if browser is not None:
                    browser.close()
                self._handoffs.pop(handoff_id, None)
                return registration_handoff(
                    "HANDOFF_TRUST_EXPANSION_REQUIRED", data.portal_url
                )
            if exc.retryable:
                self._retain_browser_for_retry(
                    browser,
                    decision,
                    handoff_id,
                    checkpoint_callback,
                    data,
                    task.id,
                )
                raise RegistrationExecutionError(
                    str(exc), retryable=True, code=exc.code
                ) from exc
            return self._browser_handoff(data, browser, "BROWSER_ERROR", handoff_id, task.id)
        except Exception:
            if browser is not None and getattr(browser, "stage", "") in {
                "SUBMITTING_REGISTRATION",
                "SUBMITTED_PENDING_RESULT",
            }:
                browser.close()
                self._handoffs.pop(handoff_id, None)
                return registration_handoff(
                    "HANDOFF_SUBMISSION_UNKNOWN",
                    data.portal_url,
                    last_external_action="SUBMISSION_UNKNOWN",
                )
            return self._browser_handoff(data, browser, "BROWSER_ERROR", handoff_id, task.id)

        if (
            self.ai_adapter is not None
            and decision is not self.ai_adapter
            and receipt.status == "NEEDS_MANUAL_REVIEW"
            and receipt.checkpoint.get("current_step") == "HANDOFF_FORM_CHANGED"
            and receipt.checkpoint.get("last_external_action")
            not in {"SUBMITTING", "SUBMISSION_UNKNOWN"}
        ):
            try:
                receipt = self.ai_adapter.resume(data, browser, checkpoint_callback)
            except (TaskCancelled, TaskLeaseLost):
                browser.close()
                self._handoffs.pop(handoff_id, None)
                raise
            except RegistrationAutomationError as exc:
                if exc.code == "TRUST_EXPANSION_REQUIRED":
                    browser.close()
                    self._handoffs.pop(handoff_id, None)
                    return registration_handoff(
                        "HANDOFF_TRUST_EXPANSION_REQUIRED", data.portal_url
                    )
                if exc.retryable:
                    self._retain_browser_for_retry(
                        browser,
                        decision,
                        handoff_id,
                        checkpoint_callback,
                        data,
                        task.id,
                    )
                    raise RegistrationExecutionError(
                        str(exc), retryable=True, code=exc.code
                    ) from exc
                return self._browser_handoff(data, browser, "AI_ACTION_REJECTED", handoff_id, task.id)
            except Exception:
                if getattr(browser, "stage", "") in {
                    "SUBMITTING_REGISTRATION",
                    "SUBMITTED_PENDING_RESULT",
                }:
                    browser.close()
                    self._handoffs.pop(handoff_id, None)
                    return registration_handoff(
                        "HANDOFF_SUBMISSION_UNKNOWN",
                        data.portal_url,
                        last_external_action="SUBMISSION_UNKNOWN",
                    )
                return self._browser_handoff(data, browser, "BROWSER_ERROR", handoff_id, task.id)

        if receipt.status == "NEEDS_MANUAL_REVIEW":
            new_handoff_id = receipt.checkpoint.get("browser_handoff_id")
            nonresumable = (
                receipt.checkpoint.get("current_step")
                in _NONRESUMABLE_HANDOFF_STEPS
            )
            if new_handoff_id and not receipt.retryable and not nonresumable:
                self._handoffs.pop(handoff_id, None)
                self._handoff_tasks.pop(handoff_id, None)
                self._handoffs[new_handoff_id] = (browser, decision)
                self._handoff_tasks[new_handoff_id] = str(task.id)
            else:
                browser.close()
                self._handoffs.pop(handoff_id, None)
                self._handoff_tasks.pop(handoff_id, None)
        else:
            browser.close()
            self._handoffs.pop(handoff_id, None)
        return RegistrationExecutionResult(receipt.status, receipt.checkpoint)

    def _retain_browser_for_retry(
        self,
        browser,
        decision,
        previous_handoff_id,
        checkpoint_callback,
        data,
        task_id=None,
    ):
        if browser is None:
            return
        new_handoff_id = str(uuid4())
        try:
            checkpoint_callback({"browser_handoff_id": new_handoff_id})
        except (TaskCancelled, TaskLeaseLost):
            browser.close()
            self._handoffs.pop(previous_handoff_id, None)
            self._handoff_tasks.pop(previous_handoff_id, None)
            raise
        self._handoffs.pop(previous_handoff_id, None)
        self._handoff_tasks.pop(previous_handoff_id, None)
        self._handoffs[new_handoff_id] = (browser, decision)
        if task_id is not None:
            self._handoff_tasks[new_handoff_id] = str(task_id)
        if data is not None:
            data.checkpoint["browser_handoff_id"] = new_handoff_id

    def _browser_handoff(self, data, browser, kind, previous_handoff_id, task_id=None):
        if browser is None:
            return registration_handoff(f"HANDOFF_{kind}", data.portal_url)
        receipt = registration_handoff(
            f"HANDOFF_{kind}",
            data.portal_url,
            browser_handoff_id=previous_handoff_id or None,
        )
        self._handoffs.pop(previous_handoff_id, None)
        self._handoff_tasks.pop(previous_handoff_id, None)
        handoff_id = receipt.checkpoint["browser_handoff_id"]
        self._handoffs[handoff_id] = (browser, None)
        if task_id is not None:
            self._handoff_tasks[handoff_id] = str(task_id)
        return receipt
