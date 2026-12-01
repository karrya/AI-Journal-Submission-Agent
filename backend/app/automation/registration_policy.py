from dataclasses import dataclass
from urllib.parse import urlsplit

from app.automation.registration_actions import (
    CheckAction,
    ClickAction,
    OpenAction,
)
from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.trust_domains import host_allowed

_DANGEROUS_LABEL_TOKENS = frozenset(
    {
        "pay",
        "purchase",
        "subscribe",
        "delete",
        "remove account",
        "cancel account",
        "submit manuscript",
        "change password",
        "authorize third party",
    }
)
_CONSENT_LABEL_TOKENS = (
    "i agree",
    "accept and",
    "terms and conditions",
    "privacy policy",
    "agree to the terms",
)


def is_dangerous_label(label: str) -> bool:
    normalized = " ".join(str(label).split()).casefold()
    return any(token in normalized for token in _DANGEROUS_LABEL_TOKENS)


@dataclass(frozen=True)
class ActionContext:
    allowed_hosts: tuple[str, ...]
    filled_keys: frozenset[str]
    step_count: int = 0
    recent_actions: tuple[str, ...] = ()
    trust_domains: tuple[str, ...] = ()
    terms_authorized: bool = False


class RegistrationActionPolicy:
    navigation_labels = frozenset(
        {"next", "back", "continue", "previous", "sign in", "verify email", "resend email"}
    )
    registration_labels = frozenset({"register", "create account", "sign up"})
    allowed_intents = frozenset(
        {
            "next",
            "continue",
            "back",
            "previous",
            "register",
            "create_account",
            "sign_up",
            "sign_in",
            "verify",
            "resend",
            "accept_terms",
            "finish",
        }
    )
    dangerous_label_tokens = _DANGEROUS_LABEL_TOKENS

    def __init__(self, *, max_steps: int = 12):
        self.max_steps = max_steps

    def validate(self, action, context):
        if context.step_count >= self.max_steps:
            raise RegistrationAutomationError("AI_STEP_LIMIT", "AI 注册步骤超过上限")
        fingerprint = f"{action.kind}:{':'.join(getattr(action, 'labels', ()))}"
        recent = (*context.recent_actions[-2:], fingerprint)
        if len(recent) == 3 and len(set(recent)) == 1:
            raise RegistrationAutomationError("AI_ACTION_LOOP", "AI 注册动作循环")
        if isinstance(action, OpenAction):
            self._validate_https_host(
                action.url, context.trust_domains, context.allowed_hosts
            )
        if isinstance(action, (ClickAction, CheckAction)):
            self._validate_labels(action.labels, context)
        if isinstance(action, ClickAction):
            self._validate_click(action, context)
        if isinstance(action, CheckAction) and not context.terms_authorized:
            raise RegistrationAutomationError(
                "AI_ACTION_NOT_ALLOWED", "条款同意缺少显式授权"
            )
        return action

    def _validate_https_host(self, url, trust_domains, allowed_hosts):
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
            has_credentials = parsed.username is not None or parsed.password is not None
        except ValueError:
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        normalized_allowed_hosts = {
            str(allowed_host).lower().rstrip(".") for allowed_host in allowed_hosts
        }
        allowed = (
            host_allowed(host, trust_domains)
            if trust_domains
            else host in normalized_allowed_hosts
        )
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or has_credentials
            or not allowed
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )

    def _validate_labels(self, labels, context):
        for label in labels:
            if is_dangerous_label(label):
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 不能执行付款、删除、投稿或改密动作"
                )
            normalized = " ".join(str(label).split()).casefold()
            if not context.terms_authorized and any(
                token in normalized for token in _CONSENT_LABEL_TOKENS
            ):
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "条款同意缺少显式授权"
                )

    def _validate_click(self, action, context):
        if action.intent is not None:
            if action.intent not in self.allowed_intents:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 动作不在允许范围"
                )
            if action.intent == "accept_terms" and not context.terms_authorized:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "条款同意缺少显式授权"
                )
            return
        allowed_labels = self.navigation_labels | self.registration_labels
        for label in action.labels:
            normalized_label = " ".join(label.split()).casefold()
            if normalized_label not in allowed_labels:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 只能点击导航或注册按钮"
                )
