from dataclasses import dataclass
from urllib.parse import urlsplit

from app.automation.registration_actions import ClickAction, OpenAction
from app.automation.registration_contracts import RegistrationAutomationError


@dataclass(frozen=True)
class ActionContext:
    allowed_hosts: tuple[str, ...]
    filled_keys: frozenset[str]
    step_count: int = 0
    recent_actions: tuple[str, ...] = ()


class RegistrationActionPolicy:
    navigation_labels = frozenset({"next", "back", "continue", "previous"})
    registration_labels = frozenset({"register", "create account", "sign up"})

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
            self._validate_https_host(action.url, context.allowed_hosts)
        if isinstance(action, ClickAction):
            self._validate_click_labels(action.labels)
        return action

    def _validate_https_host(self, url, allowed_hosts):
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
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or has_credentials
            or host not in normalized_allowed_hosts
        ):
            raise RegistrationAutomationError(
                "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )

    def _validate_click_labels(self, labels):
        allowed_labels = self.navigation_labels | self.registration_labels
        for label in labels:
            normalized_label = " ".join(label.split()).casefold()
            if normalized_label not in allowed_labels:
                raise RegistrationAutomationError(
                    "AI_ACTION_NOT_ALLOWED", "AI 只能点击导航或注册按钮"
                )
