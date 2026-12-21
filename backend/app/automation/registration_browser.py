import hashlib
import os
import random
import threading
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from playwright.sync_api import sync_playwright

_DEFAULT_SYNC_PLAYWRIGHT = sync_playwright
_shared_playwright_lock = threading.Lock()
_shared_playwrights: dict[int, list] = {}


def _acquire_playwright():
    if sync_playwright is not _DEFAULT_SYNC_PLAYWRIGHT:
        return sync_playwright().start(), False
    key = threading.get_ident()
    with _shared_playwright_lock:
        entry = _shared_playwrights.get(key)
        if entry is None:
            entry = [sync_playwright().start(), 0]
            _shared_playwrights[key] = entry
        entry[1] += 1
        return entry[0], True


def _release_playwright(manager, shared):
    if not shared or manager is None:
        return
    key = threading.get_ident()
    with _shared_playwright_lock:
        entry = _shared_playwrights.get(key)
        if entry is None or entry[0] is not manager:
            return
        entry[1] -= 1
        if entry[1] <= 0:
            _shared_playwrights.pop(key, None)
            try:
                manager.stop()
            except Exception:
                pass

from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_fields import normalize_field_text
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
from app.crawlers.url_security import UrlSecurityError

_RESOLVE_CONTROL_SCRIPT = """({labels, kind}) => {
  const normalize = (value) => (value || '')
    .replace(/\\u00a0/g, ' ')
    .replace(/\\s+/g, ' ')
    .trim()
    .toLowerCase()
    .replace(/[_\\-]+/g, ' ')
    .replace(/\\s+/g, ' ')
    .trim()
    .replace(/[:*.]+$/, '')
    .trim();
  const isVisible = (element) => {
    if (!element || element.disabled) return false;
    const style = window.getComputedStyle(element);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (element.getClientRects().length === 0) return false;
    return true;
  };
  const isCandidate = (element) => {
    const tag = element.tagName.toLowerCase();
    const type = (element.getAttribute('type') || '').toLowerCase();
    if (!isVisible(element)) return false;
    if (kind === 'select') return tag === 'select';
    if (kind === 'checkable') {
      return tag === 'input' && (type === 'checkbox' || type === 'radio');
    }
    if (tag === 'select') return false;
    if (tag === 'input' && ['hidden', 'checkbox', 'radio', 'submit', 'button',
      'file', 'image', 'reset'].includes(type)) return false;
    return tag === 'input' || tag === 'textarea';
  };
  const nearbyText = (element) => {
    const isToggle = element.tagName.toLowerCase() === 'input'
      && ['checkbox', 'radio'].includes((element.getAttribute('type') || '').toLowerCase());
    let tr = element.closest('tr');
    let depth = 0;
    while (tr && depth < 3) {
      const cells = Array.from(tr.children).filter((child) => {
        const tag = child.tagName.toLowerCase();
        return tag === 'td' || tag === 'th';
      });
      const index = cells.findIndex((cell) => cell.contains(element));
      for (let i = index - 1; i >= 0; i -= 1) {
        const text = (cells[i].innerText || '').replace(/\\u00a0/g, ' ').trim();
        if (text) return text;
      }
      if (isToggle) {
        for (let i = index + 1; i < cells.length; i += 1) {
          const text = (cells[i].innerText || '').replace(/\\u00a0/g, ' ').trim();
          if (text) return text;
        }
      }
      const parent = tr.parentElement;
      tr = parent ? parent.closest('tr') : null;
      depth += 1;
    }
    let previous = element.previousElementSibling;
    while (previous) {
      const tag = previous.tagName.toLowerCase();
      if (!['input', 'select', 'textarea', 'button', 'img', 'script', 'style', 'a'].includes(tag)) {
        const text = (previous.innerText || '').replace(/\\u00a0/g, ' ').trim();
        if (text) return text;
      }
      previous = previous.previousElementSibling;
    }
    if (isToggle) {
      let next = element.nextElementSibling;
      while (next) {
        const tag = next.tagName.toLowerCase();
        if (!['input', 'select', 'textarea', 'button', 'img', 'script', 'style', 'a'].includes(tag)) {
          const text = (next.innerText || '').replace(/\\u00a0/g, ' ').trim();
          if (text) return text;
        }
        next = next.nextElementSibling;
      }
    }
    return '';
  };
  const textsOf = (element) => {
    const texts = [];
    if (element.labels && element.labels.length) {
      for (const label of element.labels) {
        texts.push(label.innerText || label.textContent || '');
      }
    }
    for (const attr of ['aria-label', 'placeholder', 'title', 'name', 'id']) {
      const value = element.getAttribute(attr);
      if (value) texts.push(value);
    }
    const labelledBy = element.getAttribute('aria-labelledby');
    if (labelledBy) {
      for (const id of labelledBy.split(/\\s+/)) {
        const node = document.getElementById(id);
        if (node) texts.push(node.innerText || node.textContent || '');
      }
    }
    const nearby = nearbyText(element);
    if (nearby) texts.push(nearby);
    return texts.map(normalize).filter(Boolean);
  };
  const wanted = (labels || []).map(normalize).filter(Boolean);
  if (!wanted.length) return null;
  let best = null;
  let bestScore = 0;
  for (const element of Array.from(document.querySelectorAll('input, select, textarea'))) {
    if (!isCandidate(element)) continue;
    const texts = textsOf(element);
    let score = 0;
    for (const label of wanted) {
      for (const text of texts) {
        if (text === label) score = Math.max(score, 100);
        else if (text.includes(label) || label.includes(text)) {
          score = Math.max(score, 60);
        }
      }
    }
    if (score > bestScore) {
      best = element;
      bestScore = score;
    }
    if (bestScore === 100) break;
  }
  return bestScore >= 60 ? best : null;
}"""

_OBSERVE_SCRIPT = """() => {
  const normalize = (value) => (value || '').replace(/\\s+/g, ' ').trim();
  const isVisible = (element) => {
    if (!element) return false;
    const style = window.getComputedStyle(element);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    return element.getClientRects().length > 0;
  };
  const textOf = (element) => {
    const inner = normalize(element.innerText);
    if (inner) return inner;
    const image = element.querySelector && element.querySelector('img');
    if (image) {
      const src = (image.getAttribute('src') || '').split('/').pop()
        .split('?')[0].split('.').slice(0, -1).join('.');
      const imageLabel = normalize(
        image.getAttribute('alt') || src.replace(/[-_]+/g, ' ')
      );
      if (imageLabel) return imageLabel;
    }
    return normalize(
      element.getAttribute('aria-label') || element.getAttribute('title')
      || element.value || element.name || ''
    );
  };
  const nearbyText = (element) => {
    const isToggle = element.tagName.toLowerCase() === 'input'
      && ['checkbox', 'radio'].includes((element.getAttribute('type') || '').toLowerCase());
    let tr = element.closest('tr');
    let depth = 0;
    while (tr && depth < 3) {
      const cells = Array.from(tr.children).filter((child) => {
        const tag = child.tagName.toLowerCase();
        return tag === 'td' || tag === 'th';
      });
      const index = cells.findIndex((cell) => cell.contains(element));
      for (let i = index - 1; i >= 0; i -= 1) {
        const text = (cells[i].innerText || '').replace(/\\u00a0/g, ' ').trim();
        if (text) return text;
      }
      if (isToggle) {
        for (let i = index + 1; i < cells.length; i += 1) {
          const text = (cells[i].innerText || '').replace(/\\u00a0/g, ' ').trim();
          if (text) return text;
        }
      }
      const parent = tr.parentElement;
      tr = parent ? parent.closest('tr') : null;
      depth += 1;
    }
    let previous = element.previousElementSibling;
    while (previous) {
      const tag = previous.tagName.toLowerCase();
      if (!['input', 'select', 'textarea', 'button', 'img', 'script', 'style', 'a'].includes(tag)) {
        const text = (previous.innerText || '').replace(/\\u00a0/g, ' ').trim();
        if (text) return text;
      }
      previous = previous.previousElementSibling;
    }
    if (isToggle) {
      let next = element.nextElementSibling;
      while (next) {
        const tag = next.tagName.toLowerCase();
        if (!['input', 'select', 'textarea', 'button', 'img', 'script', 'style', 'a'].includes(tag)) {
          const text = (next.innerText || '').replace(/\\u00a0/g, ' ').trim();
          if (text) return text;
        }
        next = next.nextElementSibling;
      }
    }
    return '';
  };
  const activeDialogs = Array.from(document.querySelectorAll('.ui-dialog, [role=dialog]'))
    .filter((element) => (
      isVisible(element)
      && element.querySelector('button, input[type=submit], input[type=button], a[role=button]')
    ));
  const observeRoot = activeDialogs.length
    ? activeDialogs[activeDialogs.length - 1]
    : document;
  const controls = Array.from(observeRoot.querySelectorAll('input, select, textarea'))
    .filter((element) => (
      (element.getAttribute('type') || '').toLowerCase() !== 'hidden'
      && isVisible(element)
    ))
    .map((element) => {
      const labels = element.labels && element.labels.length
        ? Array.from(element.labels).map((label) => label.innerText).join(' ')
        : (element.getAttribute('aria-label') || element.getAttribute('placeholder')
           || nearbyText(element) || element.name || element.id || '');
      return {
        role: element.getAttribute('role') || element.tagName.toLowerCase(),
        label: normalize(labels),
        input_type: element.getAttribute('type') || '',
        required: Boolean(element.required)
          || String(element.getAttribute('aria-required') || '').toLowerCase() === 'true'
          || Boolean(
            element.parentElement
            && element.parentElement.querySelector
            && element.parentElement.querySelector(
              'img[src*="required"], [data-required="true"], .required'
            )
          )
          || Boolean(
            element.parentElement
            && String(element.parentElement.textContent || '').trim() === '*'
          ),
        checked: Boolean(element.checked),
        filled: (
          ['checkbox', 'radio'].includes((element.getAttribute('type') || '').toLowerCase())
            ? Boolean(element.checked)
            : (() => {
                const value = String(element.value || '').trim();
                if (!value) return false;
                if (element.tagName.toLowerCase() === 'select' && element.selectedIndex >= 0) {
                  const option = element.options[element.selectedIndex];
                  const text = normalize(option ? option.innerText : '');
                  if (/^(--- select one ---|select one|please select|请选择)$/.test(text)) {
                    return false;
                  }
                }
                return true;
              })()
        ),
        options: element.tagName.toLowerCase() === 'select'
          ? Array.from(element.options).map((option) => normalize(option.innerText))
          : [],
        disabled: Boolean(element.disabled),
        maxlength: element.getAttribute('maxlength') || '',
        autocomplete: element.getAttribute('autocomplete') || '',
        input_mode: element.getAttribute('inputmode') || '',
      };
    });
  const actionLinkPattern = /(create (an )?account|register|sign ?up|sign ?in|log ?in|login|next|continue|back|previous|verify|confirm|reset password|forgot password|reject( all)?|only necessary cookies|继续|下一步|注册|登录)/i;
  const buttons = Array.from(
    observeRoot.querySelectorAll(
      'button, input[type=submit], input[type=button], input[type=image], a[role=button], a'
    )
  )
    .filter((element) => isVisible(element))
    .filter((element) => (
      element.tagName.toLowerCase() !== 'a'
      || actionLinkPattern.test(textOf(element))
    ))
    .map((element) => ({
      label: textOf(element),
      role: element.tagName.toLowerCase() === 'a' ? 'link' : (element.getAttribute('role') || 'button'),
      enabled: !element.disabled,
    }));
  const errors = Array.from(
    document.querySelectorAll(
      '[role=alert], .error, .alert, [aria-live=assertive], .ui-dialog, [role=dialog]'
    )
  )
    .filter((element) => {
      const style = window.getComputedStyle(element);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      return element.getClientRects().length > 0;
    })
    .map((element) => normalize(element.innerText))
    .filter(Boolean);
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
        allow_robots_denied=False,
        min_action_delay=0.4,
        max_action_delay=1.2,
    ):
        self.cdp_url = cdp_url
        self.allow_robots_denied = allow_robots_denied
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
        self._shared_playwright = False
        self._browser = None
        self._context = None
        self._page = None
        self._pre_click_text = ""
        self.trust_expansion_required_host = None
        self._pending_requests = 0
        self._last_network_activity = 0.0

    def _start(self):
        if self._page is not None:
            return
        self._playwright, self._shared_playwright = _acquire_playwright()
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
        self._pending_requests = 0
        self._last_network_activity = time.monotonic()

        def request_started(_request):
            self._pending_requests += 1
            self._last_network_activity = time.monotonic()

        def request_finished(_request):
            self._pending_requests = max(0, self._pending_requests - 1)
            self._last_network_activity = time.monotonic()

        on_event = getattr(self._page, "on", None)
        if callable(on_event):
            on_event("request", request_started)
            on_event("requestfinished", request_finished)
            on_event("requestfailed", request_finished)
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

    def _assert_url_checker(self, url):
        if self.url_checker is None:
            return
        try:
            self.url_checker.assert_allowed(url)
        except UrlSecurityError as exc:
            if not self.allow_robots_denied or "robots" not in str(exc):
                raise
            try:
                self.url_checker.assert_allowed(url, respect_robots=False)
            except TypeError:
                policy = getattr(self.url_checker, "policy", None)
                if policy is None:
                    raise exc
                policy.resolve(url)

    def attach(self):
        self._start()
        if self._page is None:
            raise RegistrationAutomationError(
                "BROWSER_NOT_OPENED", "无法连接现有浏览器"
            )
        self._assert_allowed(self._page.url)
        self._assert_url_checker(self._page.url)
        return self._page.url

    def open(self, url):
        self.trust_expansion_required_host = None
        self._assert_allowed(url)
        self._assert_url_checker(url)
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
        self._assert_url_checker(self._page.url)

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

    @staticmethod
    def _escape_selector_value(value):
        return str(value).replace("\\", "\\\\").replace('"', '\\"')

    def _locate_control(self, target, labels, *, kind):
        for label in labels:
            field = target.get_by_label(label, exact=False)
            if field.count():
                return field.first
        for label in labels:
            escaped = self._escape_selector_value(label)
            for selector in (
                f'[aria-label="{escaped}"]',
                f'[placeholder="{escaped}"]',
                f'[name="{escaped}"]',
                f'#{escaped}',
            ):
                try:
                    locator = target.locator(selector)
                    if locator.count() == 1:
                        return locator
                except Exception:
                    continue
        evaluator = getattr(target, "evaluate_handle", None)
        if callable(evaluator):
            handle = evaluator(
                _RESOLVE_CONTROL_SCRIPT,
                {"labels": list(labels), "kind": kind},
            )
            as_element = getattr(handle, "as_element", None)
            element = as_element() if callable(as_element) else handle
            if element is not None:
                return element
            dispose = getattr(handle, "dispose", None)
            if callable(dispose):
                dispose()
        return None

    @staticmethod
    def _dispose_control(control):
        dispose = getattr(control, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass

    def _action_targets(self, frame_path):
        if frame_path:
            return [self._frame(frame_path)]
        targets = [self._page]
        try:
            targets.extend(
                frame
                for frame in self._page.frames
                if frame != self._page.main_frame
            )
        except Exception:
            pass
        return targets

    def fill(self, labels, value, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        control = None
        for target in self._action_targets(frame_path):
            control = self._locate_control(target, labels, kind="fillable")
            if control is not None:
                break
        if control is None:
            raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])
        try:
            control.fill(value)
        finally:
            self._dispose_control(control)

    @staticmethod
    def _select_option(control, option):
        options = []
        evaluator = getattr(control, "evaluate", None)
        if callable(evaluator):
            options = evaluator(
                """element => Array.from(element.options || []).map((option) => ({
                    value: option.value,
                    label: (option.innerText || option.textContent || '').trim(),
                }))"""
            )
        wanted = normalize_field_text(option)
        candidates = [
            (item.get("value", ""), normalize_field_text(item.get("label", "")))
            for item in options
        ]
        match = next(
            (item for item in candidates if item[1] == wanted),
            None,
        )
        if match is None:
            match = next(
                (
                    item
                    for item in candidates
                    if item[1] and (wanted in item[1] or item[1] in wanted)
                ),
                None,
            )
        if match is None:
            match = next(
                (
                    item
                    for item in candidates
                    if normalize_field_text(item[0]) == wanted
                ),
                None,
            )
        if match is not None:
            control.select_option(value=match[0])
            return
        if not options:
            control.select_option(label=option)
            return
        raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", option)

    @staticmethod
    def _is_country_select(control):
        evaluator = getattr(control, "evaluate", None)
        if not callable(evaluator):
            return False
        try:
            return bool(
                evaluator(
                    """element => {
                        const dataset = element.dataset || {};
                        const text = [
                            element.name || '',
                            element.id || '',
                            element.getAttribute('aria-label') || '',
                        ].join(' ');
                        return Boolean(dataset.countrySelect) || /country/i.test(text);
                    }"""
                )
            )
        except Exception:
            return False

    def _settle_navigation(self, timeout_ms=15000, grace_ms=1200):
        page = self._page
        if page is None or not callable(getattr(page, "wait_for_timeout", None)):
            return
        deadline = time.monotonic() + timeout_ms / 1000.0
        started = time.monotonic()
        changed = False
        while time.monotonic() < deadline:
            if self.challenge_kind() is not None:
                return
            pending = getattr(self, "_pending_requests", 0)
            try:
                state = page.evaluate(
                    """() => ({
                        ready: document.readyState,
                        title: document.title || '',
                        url: location.href,
                    })"""
                )
            except Exception:
                changed = True
                page.wait_for_timeout(150)
                continue
            ready = str(state.get("ready") or "")
            title = str(state.get("title") or "").strip().lower()
            loading = (
                ready == "loading"
                or title.startswith("loading http")
                or title == "loading"
            )
            if loading or pending > 0:
                changed = True
            elif changed:
                page.wait_for_timeout(250)
                if getattr(self, "_pending_requests", 0) == 0:
                    return
            elif time.monotonic() - started >= grace_ms / 1000.0:
                return
            page.wait_for_timeout(100)

    def select(self, labels, option, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        control = None
        for target in self._action_targets(frame_path):
            control = self._locate_control(target, labels, kind="select")
            if control is not None:
                break
        if control is None:
            raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])
        try:
            self._select_option(control, option)
            country_like = self._is_country_select(control)
        finally:
            self._dispose_control(control)
        if country_like:
            self._settle_navigation()

    def check(self, labels, frame_path=""):
        self._pause()
        self._assert_allowed(self._page.url)
        control = None
        for target in self._action_targets(frame_path):
            control = self._locate_control(target, labels, kind="checkable")
            if control is not None:
                break
        if control is None:
            raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])
        try:
            control.check()
        finally:
            self._dispose_control(control)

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
        control = None
        for target in self._action_targets(frame_path):
            control = self._locate_control(target, labels, kind="fillable")
            if control is not None:
                break
        if control is None:
            raise RegistrationAutomationError("FORM_FIELD_NOT_FOUND", labels[0])
        try:
            control.fill(value)
        finally:
            self._dispose_control(control)

    def _body_text(self) -> str:
        if self._page is None:
            return ""
        try:
            locator = self._page.locator("body")
            target = getattr(locator, "first", locator)
            return target.inner_text()
        except Exception:
            try:
                return str(
                    self._page.evaluate(
                        "() => (document.body && document.body.innerText) || ''"
                    )
                    or ""
                )
            except Exception:
                return ""

    def click(self, labels, frame_path=""):
        self._pause()
        for target in self._action_targets(frame_path):
            if self._click_in_target(target, labels):
                return
        raise RegistrationAutomationError("FORM_ACTION_NOT_FOUND", labels[0])

    def _click_in_target(self, target, labels):
        for label in labels:
            for role in ("button", "link"):
                button = target.get_by_role(role, name=label, exact=False)
                if not button.count():
                    continue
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
                if role == "link":
                    action = button.first.evaluate(
                        "a => a.getAttribute('href') || window.location.href"
                    )
                    if not str(action).lower().startswith("javascript:"):
                        self._assert_allowed(urljoin(self._page.url, action))
                else:
                    action = button.first.evaluate(
                        """button => button.getAttribute('formaction')
                            || button.form?.getAttribute('action')
                            || window.location.href"""
                    )
                    self._assert_allowed(urljoin(self._page.url, action))
                self._pre_click_text = self._body_text()
                button.first.click()
                if self.challenge_kind() is None:
                    self._settle_navigation(timeout_ms=3000)
                return True
            fallback = target.locator(
                "button, input[type=submit], input[type=button], input[type=image]"
            )
            for index in range(min(fallback.count(), 100)):
                candidate = fallback.nth(index)
                try:
                    meta = candidate.evaluate(
                        """button => {
                          const img = button.querySelector && button.querySelector('img');
                          const src = img
                            ? (img.getAttribute('src') || '').split('/').pop()
                                .split('?')[0].split('.').slice(0, -1).join('.')
                            : '';
                          return {
                            text: (button.innerText || '').trim(),
                            aria: (button.getAttribute('aria-label') || button.getAttribute('title') || '').trim(),
                            image: img ? (img.getAttribute('alt') || src.replace(/[-_]+/g, ' ')).trim() : '',
                            value: (button.value || '').trim(),
                            name: (button.getAttribute('name') || '').trim(),
                            visible: button.getClientRects().length > 0,
                          };
                        }"""
                    )
                    if not meta.get("visible"):
                        continue
                    resolved_text = (
                        meta.get("text")
                        or meta.get("aria")
                        or meta.get("image")
                        or meta.get("value")
                    )
                    if is_dangerous_label(resolved_text or ""):
                        raise RegistrationAutomationError(
                            "AI_ACTION_NOT_ALLOWED", "AI 不能点击危险按钮"
                        )
                    needle = " ".join(label.split()).casefold()
                    candidates = [
                        str(meta.get(key) or "").casefold()
                        for key in ("text", "aria", "image", "value", "name")
                    ]
                    if not any(
                        value and (needle == value or needle in value)
                        for value in candidates
                    ):
                        continue
                    action = candidate.evaluate(
                        """button => button.getAttribute('formaction')
                            || button.form?.getAttribute('action')
                            || window.location.href"""
                    )
                    self._assert_allowed(urljoin(self._page.url, action))
                    self._pre_click_text = self._body_text()
                    candidate.click()
                    if self.challenge_kind() is None:
                        self._settle_navigation(timeout_ms=3000)
                    return True
                except RegistrationAutomationError:
                    raise
                except Exception:
                    continue
        return False

    def observe_structured(self, *, sensitive_values=()):
        if self._page is None:
            raise RegistrationAutomationError(
                "BROWSER_NOT_OPENED", "浏览器尚未打开"
            )
        self._assert_allowed(self._page.url)
        try:
            self._page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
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
            raw = None
            for attempt in range(3):
                try:
                    raw = frame.evaluate(_OBSERVE_SCRIPT)
                    break
                except Exception:
                    if attempt < 2:
                        try:
                            self._page.wait_for_timeout(300)
                            self._page.wait_for_load_state(
                                "domcontentloaded", timeout=2000
                            )
                        except Exception:
                            pass
            if raw is None:
                continue
            headings.append(str(raw.get("heading", "")))
            controls.extend(
                ObservedControl(
                    role=str(item.get("role", "input")),
                    label=_redact(item.get("label", ""), sensitive_values)[:200],
                    input_type=item.get("input_type") or None,
                    required=bool(item.get("required")),
                    checked=bool(item.get("checked")),
                    filled=bool(item.get("filled")),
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
                    label=_redact(item.get("label", ""), sensitive_values)[:200],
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
                    "input_type": item.input_type,
                    "required": item.required,
                    "checked": item.checked,
                    "filled": item.filled,
                    "disabled": item.disabled,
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
        if self._page is not None and not self._page.is_closed():
            return False
        if self._context is not None:
            open_pages = [
                page for page in self._context.pages if not page.is_closed()
            ]
            if open_pages:
                self._page = open_pages[-1]
                return False
        return self._page is not None and self._page.is_closed()

    def body_text(self):
        if self._page is None:
            return ""
        try:
            return self._body_text()[:5000]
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
            f"{self._body_text()}"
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
            body_text = self._body_text()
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
        body_text = self._body_text()
        if success_marker not in body_text:
            return None
        if self._pre_click_text and success_marker in self._pre_click_text:
            return None
        payload = f"{sanitize_url(self._page.url)}|{success_marker}"
        return "success-page:" + hashlib.sha256(
            payload.encode("utf-8")
        ).hexdigest()

    def _stop_playwright(self):
        if self._playwright is not None:
            if self._shared_playwright:
                _release_playwright(self._playwright, True)
            else:
                self._playwright.stop()
        self._playwright = None
        self._shared_playwright = False

    def close(self):
        if self.cdp_url:
            self._context = None
            self._browser = None
            self._page = None
            self._stop_playwright()
            return
        if self._context is not None:
            self._context.close()
        if self._browser is not None:
            self._browser.close()
        self._stop_playwright()
        self._context = None
        self._browser = None
        self._page = None
