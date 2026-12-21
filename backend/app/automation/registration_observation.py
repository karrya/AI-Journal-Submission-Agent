import re
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field


class ObservedControl(BaseModel):
    role: str = Field(default="input", max_length=32)
    label: str = Field(default="", max_length=200)
    input_type: str | None = Field(default=None, max_length=32)
    required: bool = False
    checked: bool = False
    filled: bool = False
    options: tuple[str, ...] = ()
    disabled: bool = False
    frame_path: str = Field(default="", max_length=500)
    maxlength: int | None = None
    autocomplete: str | None = Field(default=None, max_length=64)
    input_mode: str | None = Field(default=None, max_length=32)


class ObservedButton(BaseModel):
    label: str = Field(default="", max_length=200)
    role: str = Field(default="button", max_length=32)
    enabled: bool = True
    frame_path: str = Field(default="", max_length=500)


class ObservationSignals(BaseModel):
    captcha: bool = False
    mfa: bool = False
    email_verification: bool = False
    consent_required: bool = False
    consent_acknowledgement_required: bool = False


class RegistrationObservation(BaseModel):
    url: str = Field(max_length=2048)
    title: str = Field(default="", max_length=300)
    step_index: int = 0
    heading: str = Field(default="", max_length=500)
    controls: tuple[ObservedControl, ...] = ()
    buttons: tuple[ObservedButton, ...] = ()
    errors: tuple[str, ...] = ()
    signals: ObservationSignals = Field(default_factory=ObservationSignals)


_CAPTCHA_MARKERS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "are you a robot",
    "人机验证",
)
_MFA_MARKERS = (
    "mfa",
    "2fa",
    "two-factor",
    "multi-factor",
    "one-time code",
    "多因素",
)
_EMAIL_MARKERS = (
    "check your email",
    "verify your email",
    "confirmation email",
    "verification email",
    "查收邮件",
    "验证邮箱",
)
_CONSENT_MARKERS = (
    "i agree",
    "terms of service",
    "privacy policy",
    "同意",
    "条款",
)
_CONSENT_CONTROL_MARKERS = (
    "agree",
    "consent",
    "privacy",
    "terms",
    "acknowledg",
    "条款",
    "同意",
    "隐私",
    "确认",
)


_UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_LONG_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{24,}")


def sanitize_url(url: str, *, sensitive_values=()) -> str:
    parsed = urlsplit(url)
    path = parsed.path or "/"
    for value in sorted(
        (item for item in sensitive_values if item), key=len, reverse=True
    ):
        path = path.replace(value, "[REDACTED]")
    path = _UUID_PATTERN.sub("[REDACTED]", path)
    path = _LONG_TOKEN_PATTERN.sub("[REDACTED]", path)
    path = re.sub(r"[0-9a-fA-F]{16,}", "[REDACTED]", path)
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _requires_consent_acknowledgement(controls) -> bool:
    strong_markers = ("privacy", "terms", "acknowledg", "隐私", "条款")
    for control in controls:
        input_type = (getattr(control, "input_type", "") or "").casefold()
        if input_type not in {"checkbox", "radio"}:
            continue
        if getattr(control, "checked", False) or getattr(control, "disabled", False):
            continue
        label = str(getattr(control, "label", "") or "").casefold()
        if not any(marker in label for marker in _CONSENT_CONTROL_MARKERS):
            continue
        strong = any(marker in label for marker in strong_markers)
        if getattr(control, "required", False) or strong:
            return True
    return False


def detect_signals(
    *texts: str,
    controls=(),
    buttons=(),
) -> ObservationSignals:
    text = " ".join(str(item) for item in texts).lower()
    labels = " ".join(
        [control.label for control in controls] + [button.label for button in buttons]
    ).lower()
    haystack = f"{text} {labels}"
    return ObservationSignals(
        captcha=any(marker in haystack for marker in _CAPTCHA_MARKERS),
        mfa=any(marker in haystack for marker in _MFA_MARKERS),
        email_verification=any(marker in haystack for marker in _EMAIL_MARKERS),
        consent_required=any(marker in haystack for marker in _CONSENT_MARKERS),
        consent_acknowledgement_required=_requires_consent_acknowledgement(
            controls
        ),
    )
