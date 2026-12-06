import hashlib
import os
import random
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from playwright.sync_api import sync_playwright

from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_model import _redact
from app.automation.registration_observation import (
    ObservedButton,
    ObservedControl,
    RegistrationObservation,
    detect_signals,
    sanitize_url,
)
from app.automation.registration_policy import is_dangerous_label
from app.automation.trust_domains import host_allowed

_OBSERVE_SCRIPT = """() => {
  const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
  const textOf = (element) => normalize(
    element.innerText || element.value || element.getAttribute('aria-label') || element.name || ''
  );
  const controls = Array.from(document.querySelectorAll('input, select, textarea'))
    .map((element) => {
      const labels = element.labels && element.labels.length
        ? Array.from(element.labels).map((label) => label.innerText).join(' ')
        : (element.getAttribute('aria-label') || element.name || '');
      return {
        role: element.getAttribute('role') || element.tagName.toLowerCase(),
        label: normalize(labels),
        input_type: element.getAttribute('type') || '',
        required: Boolean(element.required),
        options: element.tagName.toLowerCase() === 'select'
          ? Array.from(element.options).map((option) => normalize(option.innerText))
          : [],
        disabled: Boolean(element.disabled),
        maxlength: element.getAttribute('maxlength') || '',
        autocomplete: element.getAttribute('autocomplete') || '',
        input_mode: element.getAttribute('inputmode') || '',
      };
    });
  const buttons = Array.from(
    document.querySelectorAll('button, input[type=submit], input[type=button], a[role=button]')
  ).map((element) => ({
    label: textOf(element),
    role: element.getAttribute('role') || 'button',
    enabled: !element.disabled,
  }));
  const errors = Array.from(
    document.querySelectorAll('[role=alert], .error, .alert, [aria-live=assertive]')
  ).map((element) => normalize(element.innerText));
  const headings = Array.from(document.querySelectorAll('h1, h2'))
    .map((element) => normalize(element.innerText))
    .filter(Boolean)
    .slice(0, 3);
  return {controls, buttons, errors, heading: headings.join(' ')};
}"""

_CHALLENGE_SCRIPT = """(preferEmail) => {
  const text = ((document.body && document.body.innerText) || '').toLowerCase();
  const heading = Array.from(document.querySelectorAll('h1, h2'))
    .map((element) => ((element.innerText || '').toLowerCase())).join(' ');
  const title = (document.title || '').toLowerCase();
  const url = (location.href || '').toLowerCase();
  const widget = Boolean(document.querySelector(
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], ' +
    'iframe[src*="challenges.cloudflare.com"], .g-recaptcha, .h-captcha, ' +
    '.cf-turnstile, #cf-turnstile, #cf-turnstile-wrapper, [data-sitekey]'
  ));
  const captcha = widget || /captcha|recaptcha|hcaptcha|turnstile|verify you are human|verifying you are human|are you a robot|just a moment|checking your browser|needs to review the security|人机验证/.test(`${text} ${title} ${heading}`);
  const email = /check your email|verify your email|confirmation email|verification email|sent (?:a |the )?verification code[^.]{0,40}email|verification code[^.]{0,40}email address|emailed to you|查收邮件|验证邮箱|验证码.*邮箱|邮箱.*验证码/.test(text);
  const strongMfa = /mfa|2fa|two-factor|multi-factor|authenticator|多因素/.test(text);
  const otp = /verification code|one-time code|验证码/.test(text);
  const mfa = !email && (strongMfa || (!preferEmail && otp));
  const password = document.querySelectorAll('input[type=password]').length > 0;
  const signIn = /sign in|log in|login|登录/.test(`${title} ${heading} ${url}`);
  const register = /register|sign up|create account|注册/.test(`${title} ${heading}`);
  return {captcha, mfa, email, login: password && signIn && !register};
}"""


class VisibleRegistrationBrowser:
    def __init__(
        self,
        *,
        allowed_hosts=(),
        trust_domains=(),
        headless=False,
        url_checker=None,
        locale="en-US",
        timezone_id=None,
        proxy_url=None,
        cdp_url=None,
        min_action_delay=0.4,
        max_action_delay=1.2,
    ):
        self.cdp_url = cdp_url
        self.allowed_hosts = {host.lower().rstrip(".") for host in allowed_hosts}
        self.trust_domains = tuple(
            host.lower().rstrip(".") for host in trust_domains
        )
        self.headless = headless
        self.url_checker = url_checker
        self.locale = locale
        self.timezone_id = timezone_id
        self.proxy_url = proxy_url
        self.min_action_delay = max(0.0, float(min_action_delay))
        self.max_action_delay = max(
            self.min_action_delay, float(max_action_delay)
        )
        self.stage = ""
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._pre_click_text = ""
        self.trust_expansion_required_host = None

    def _start(self):
        if self._page is not None:
            return
        self._playwright = sync_playwright().start()
        if self.cdp_url:
            self._browser = self._playwright.chromium.connect_over_cdp(
                self.cdp_url
            )
            contexts = self._browser.contexts
            self._context = (
                contexts[0] if contexts else self._browser.new_context()
            )
            pages = self._context.pages
            self._page = (
                pages[0] if pages else self._context.new_page()
            )
            return
        args = [
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
        ]
        launch_kwargs = {"headless": self.headless, "args": args}
        if self.proxy_url:
            launch_kwargs["proxy"] = {"server": self.proxy_url}
        channel = os.environ.get("PLAYWRIGHT_CHROMIUM_CHANNEL", "chrome")
        try:
            self._browser = self._playwright.chromium.launch(
                channel=channel, **launch_kwargs
            )
        except Exception:
            self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            accept_downloads=False,
            ignore_https_errors=False,
            java_script_enabled=True,
            locale=self.locale,
            timezone_id=self.timezone_id,
            viewport={"width": 1280, "height": 800},
            device_scale_factor=1,
        )
        self._context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        self._page = self._context.new_page()
        self._page.route("**/*", self._guard_request)

    def _assert_allowed(self, url):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        host_ok = host == "challenges.cloudflare.com" or (
            host_allowed(host, self.trust_domains)
            if self.trust_domains
            else host in self.allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
            or not host_ok
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )

    def _guard_request(self, route):
        try:
            self._assert_allowed(route.request.url)
        except RegistrationAutomationError:
            request = route.request
            if (
                getattr(request, "resource_type", None) == "document"
                and self._page is not None
                and getattr(request, "frame", None) == self._page.main_frame
            ):
                parsed = urlsplit(request.url)
                self.trust_expansion_required_host = (
                    parsed.hostname or ""
                ).lower().rstrip(".")
            route.abort()
            return
        route.continue_()

    def attach(self):
        self._start()
        if self._page is None:
            raise RegistrationAutomationError(
                "BROWSER_NOT_OPENED", "无法连接现有浏览器"
            )
        self._assert_allowed(self._page.url)
        if self.url_checker is not None:
            self.url_checker.assert_allowed(self._page.url)
        return self._page.url

    def open(self, url):
        self.trust_expansion_required_host = None
        self._assert_allowed(url)
        if self.url_checker is not None:
            self.url_checker.assert_allowed(url)
        self._start()
        try:
            self._page.goto(url, wait_until="domcontentloaded")
        except Exception:
            if self.trust_expansion_required_host:
                raise RegistrationAutomationError(
                    "TRUST_EXPANSION_REQUIRED",
                    f"https://{self.trust_expansion_required_host}/",
                ) from None
            raise
        if self.trust_expansion_required_host:
            raise RegistrationAutomationError(
                "TRUST_EXPANSION_REQUIRED",
                f"https://{self.trust_expansion_required_host}/",
            )
        self._assert_allowed(self._page.url)
        if self.url_checker is not None:
            self.url_checker.assert_allowed(self._page.url)

    def _pause(self):
        if self.max_action_delay <= 0:
            return
        time.sleep(random.uniform(self.min_action_delay, self.max_action_delay))

    def _frame(self, frame_path):
        if not frame_path:
            return self._page
        for frame in self._page.frames:
            if frame_path in {frame.name, frame.url}:
                return frame
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", frame_path)

    def fill(self, labels, value, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            field = target.get_by_label(label, exact=False)
            if field.count():
                field.first.fill(value)
                return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def select(self, labels, option, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            field = target.get_by_label(label, exact=False)
            if field.count():
                field.first.select_option(label=option)
                return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def check(self, labels, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            field = target.get_by_label(label, exact=False)
            if field.count():
                field.first.check()
                return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def wait(self, max_seconds):
        self._assert_allowed(self._page.url)
        self._page.wait_for_timeout(min(int(max_seconds), 30) * 1000)

    def fill_otp(self, labels, code, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            fields = target.get_by_label(label, exact=False)
            if fields.count() == len(code):
                for index, digit in enumerate(code):
                    fields.nth(index).fill(digit)
                return
        raise RegistrationAutomationError(
            "EMAIL_AMBIGUOUS", "验证码输入框不唯一"
        )

    def fill_manual(self, labels, value, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        target = self._frame(frame_path)
        for label in labels:
            field = target.get_by_label(label, exact=False)
            if field.count():
                field.first.fill(value)
                return
            escaped = str(label).replace("\\", "\\\\").replace('"', '\\"')
            for selector in (f'[name="{escaped}"]', f'#{escaped}'):
                locator = target.locator(selector)
                if locator.count() == 1:
                    locator.fill(value)
                    return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])

    def click(self, labels, frame_path=""):
        self._pause()
        target = self._frame(frame_path)
        for label in labels:
            button = target.get_by_role("button", name=label, exact=False)
            if button.count():
                read_text = getattr(button.first, "inner_text", None)
                if callable(read_text):
                    try:
                        resolved_text = read_text()
                    except Exception:
                        raise RegistrationAutomationError(
                            "AI_ACTION_NOT_ALLOWED", "无法确认按钮文本"
                        ) from None
                    if is_dangerous_label(resolved_text):
                        raise RegistrationAutomationError(
                            "AI_ACTION_NOT_ALLOWED", "AI 不能点击危险按钮"
                        )
                action = button.first.evaluate(
                    """button => button.getAttribute('formaction')
                        || button.form?.getAttribute('action')
                        || window.location.href"""
                )
                self._assert_allowed(urljoin(self._page.url, action))
                self._pre_click_text = self._page.locator("body").inner_text()
                button.first.click()
                return
        raise RegistrationAutomationError("FORM_ACTION_NOT_FOUND", labels[0])

    def observe_structured(self, *, sensitive_values=()):
        if self._page is None:
            raise RegistrationAutomationError(
                "BROWSER_NOT_OPENED", "浏览器尚未打开"
            )
        self._assert_allowed(self._page.url)
        controls = []
        buttons = []
        errors = []
        headings = []
        for frame in self._page.frames:
            frame_path = "" if frame == self._page.main_frame else _redact(
                frame.name
                or sanitize_url(
                    frame.url, sensitive_values=sensitive_values
                ),
                sensitive_values,
            )
            try:
                raw = frame.evaluate(_OBSERVE_SCRIPT)
            except Exception:
                continue
            headings.append(str(raw.get("heading", "")))
            controls.extend(
                ObservedControl(
                    role=str(item.get("role", "input")),
                    label=_redact(item.get("label", ""), sensitive_values),
                    input_type=item.get("input_type") or None,
                    required=bool(item.get("required")),
                    options=tuple(
                        _redact(option, sensitive_values)
                        for option in (item.get("options") or [])
                    )[:50],
                    disabled=bool(item.get("disabled")),
                    frame_path=frame_path[:500],
                    maxlength=(
                        int(item["maxlength"])
                        if str(item.get("maxlength", "")).isdigit()
                        else None
                    ),
                    autocomplete=item.get("autocomplete") or None,
                    input_mode=item.get("input_mode") or None,
                )
                for item in raw.get("controls", [])[:50]
            )
            buttons.extend(
                ObservedButton(
                    label=_redact(item.get("label", ""), sensitive_values),
                    role=str(item.get("role", "button")),
                    enabled=bool(item.get("enabled", True)),
                    frame_path=frame_path[:500],
                )
                for item in raw.get("buttons", [])[:50]
            )
            errors.extend(
                _redact(item, sensitive_values) for item in raw.get("errors", [])[:20]
            )
        heading = " ".join(item for item in headings if item)
        return RegistrationObservation(
            url=sanitize_url(
                self._page.url, sensitive_values=sensitive_values
            ),
            title=_redact(self._page.title(), sensitive_values)[:300],
            heading=_redact(heading, sensitive_values)[:500],
            controls=tuple(controls),
            buttons=tuple(buttons),
            errors=tuple(errors),
            signals=detect_signals(
                heading, *errors, controls=controls, buttons=buttons
            ),
        )

    def observe(self, *, sensitive_values=()):
        observation = self.observe_structured(sensitive_values=sensitive_values)
        return {
            "url": observation.url,
            "controls": [
                {
                    "label": item.label,
                    "required": item.required,
                    "options": list(item.options),
                    "frame_path": item.frame_path,
                }
                for item in observation.controls[:50]
            ],
            "buttons": [item.label for item in observation.buttons[:50]],
            "errors": list(observation.errors[:20]),
            "signals": observation.signals.model_dump(),
        }

    def bring_to_front(self):
        if self._page is not None:
            self._page.bring_to_front()

    def is_closed(self):
        return self._page is not None and self._page.is_closed()

    def body_text(self):
        if self._page is None:
            return ""
        try:
            return self._page.locator("body").inner_text()[:5000]
        except Exception:
            return ""

    def challenge_kind(self, *, prefer_email=False):
        if self._page is None:
            return None
        try:
            raw = self._page.evaluate(_CHALLENGE_SCRIPT, prefer_email)
        except TypeError:
            try:
                raw = self._page.evaluate(_CHALLENGE_SCRIPT)
            except Exception:
                raw = None
        except Exception:
            raw = None
        if isinstance(raw, dict):
            if raw.get("captcha"):
                return "CAPTCHA"
            if raw.get("login"):
                return "LOGIN"
            if raw.get("mfa") and not (prefer_email and raw.get("email")):
                return "MFA"
            return None
        title_method = getattr(self._page, "title", None)
        page_title = title_method() if callable(title_method) else ""
        text = (
            f"{page_title} "
            f"{self._page.locator('body').inner_text()}"
        ).lower()
        if (
            "captcha" in text
            or "just a moment" in text
            or "checking your browser" in text
            or "verifying you are human" in text
        ):
            return "CAPTCHA"
        strong_mfa = ("mfa", "2fa", "multi-factor", "authenticator", "多因素")
        if any(marker in text for marker in strong_mfa):
            return "MFA"
        email_otp = ("verification code", "one-time code", "验证码")
        if not prefer_email and any(marker in text for marker in email_otp):
            return "MFA"
        return None

    def intervention_for(self, *, prefer_email=False):
        return self.challenge_kind(prefer_email=prefer_email)

    @property
    def intervene_on(self):
        return self.intervention_for(prefer_email=False)

    def intervene(self, kind, checkpoint):
        return {
            "current_step": f"HANDOFF_{kind}",
            "browser_handoff_id": str(uuid4()),
            **checkpoint,
        }

    def registration_account_id(self, success_marker=None):
        marker = self._page.locator("[data-account-id]")
        if not marker.count():
            return None
        if success_marker is not None:
            body_text = self._page.locator("body").inner_text()
            if success_marker not in body_text:
                return None
            if self._pre_click_text and success_marker in self._pre_click_text:
                return None
        return marker.first.get_attribute("data-account-id")

    def registration_evidence(self, success_marker=None):
        account_id = self.registration_account_id(success_marker)
        if account_id:
            return account_id
        if success_marker is None:
            return None
        body_text = self._page.locator("body").inner_text()
        if success_marker not in body_text:
            return None
        if self._pre_click_text and success_marker in self._pre_click_text:
            return None
        payload = f"{sanitize_url(self._page.url)}|{success_marker}"
        return "success-page:" + hashlib.sha256(
            payload.encode("utf-8")
        ).hexdigest()

    def close(self):
        if self.cdp_url:
            self._context = None
            self._browser = None
            self._page = None
            if self._playwright is not None:
                self._playwright.stop()
            self._playwright = None
            return
        if self._context is not None:
            self._context.close()
        if self._browser is not None:
            self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._context = None
        self._browser = None
        self._playwright = None
        self._page = None
