import json

import httpx

from app.automation.registration_contracts import RegistrationAutomationError
from app.core.config import get_settings

ACTION_INSTRUCTIONS = """你是期刊注册页面的操作代理。只返回 JSON 对象，不要返回解释。
允许的动作：
- {"kind":"open","url":"https://..."}
- {"kind":"fill","field_key":"given_name|middle_name|family_name|display_name|orcid|login_name|secret|confirm_secret|phone_country_code|phone_number|institution_name|department|position_title|city|postal_code|country_code|title|preferred_name","labels":["页面标签"],"frame_path":"可选，来自观察中的 frame_path"}
- {"kind":"select","field_key":"country_code","option":"选项标签（必须来自观察中的 options）","labels":["页面标签"],"frame_path":"可选"}
- {"kind":"click","intent":"next|continue|back|previous|register|create_account|sign_up|sign_in|verify|resend|finish","labels":["页面标签"],"frame_path":"可选"}
- {"kind":"wait","max_seconds":1}
- {"kind":"finish","success_marker":"注册成功后才出现的文本"}
- {"kind":"handoff","reason":"DATA_INCOMPLETE|FORM_CHANGED|CAPTCHA|MFA|SUBMISSION_UNKNOWN|TERMS_NOT_AUTHORIZED|EMAIL_AMBIGUOUS|TRUST_EXPANSION_REQUIRED|ROBOTS"}
不要提供字段值、脚本或选择器。不要点击投稿、删除、购买或订阅类按钮。不要勾选条款；遇到条款时返回 handoff，reason 使用 TERMS_NOT_AUTHORIZED。"""


def _redact(text: str, sensitive_values: tuple[str, ...], *, limit: int = 12000) -> str:
    redacted = str(text)
    for value in sorted(
        (item for item in sensitive_values if item), key=len, reverse=True
    ):
        redacted = redacted.replace(value, "[REDACTED]")
    return redacted[:limit]


class RegistrationModelClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        http_client=None,
        timeout: float = 30.0,
    ):
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.kimi_api_key
        self.base_url = (base_url or settings.kimi_base_url).rstrip("/")
        self.model = model or settings.kimi_model
        self.temperature = settings.kimi_temperature
        self.http_client = http_client or httpx.Client(timeout=timeout)
        self.timeout = timeout

    def propose(self, observation):
        if not self.api_key:
            raise RegistrationAutomationError(
                "AI_NOT_CONFIGURED", "未配置 AI 注册模型", retryable=False
            )
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": ACTION_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(observation, ensure_ascii=False),
                },
            ],
        }
        try:
            response = self.http_client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise RegistrationAutomationError(
                "AI_UNAVAILABLE", "AI 注册模型不可用", retryable=True
            ) from exc
        if response.status_code == 429:
            raise RegistrationAutomationError(
                "AI_RATE_LIMIT", "AI 注册模型限流", retryable=True
            )
        if response.status_code >= 500:
            raise RegistrationAutomationError(
                "AI_SERVER_ERROR", "AI 注册模型服务异常", retryable=True
            )
        if response.status_code >= 400:
            raise RegistrationAutomationError(
                "AI_REQUEST_REJECTED", "AI 注册模型拒绝了请求", retryable=False
            )
        try:
            content = response.json()["choices"][0]["message"]["content"]
            action = json.loads(content)
        except (IndexError, KeyError, TypeError, ValueError):
            raise RegistrationAutomationError(
                "AI_INVALID_RESPONSE", "AI 返回了无效动作", retryable=False
            ) from None
        if not isinstance(action, dict):
            raise RegistrationAutomationError(
                "AI_INVALID_RESPONSE", "AI 返回了无效动作", retryable=False
            )
        return action
