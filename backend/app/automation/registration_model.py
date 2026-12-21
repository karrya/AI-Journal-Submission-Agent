import json

import httpx

from app.automation.registration_contracts import RegistrationAutomationError
from app.core.config import get_settings

ACTION_INSTRUCTIONS = """你是期刊注册页面的操作代理。只返回 JSON 对象，不要返回解释。
允许的动作：
- {"kind":"open","url":"https://..."}
- {"kind":"fill","field_key":"given_name|middle_name|family_name|display_name|orcid|salutation|degree|login_name|secret|confirm_secret|phone_country_code|phone_number|institution_name|department|position_title|address_line1|address_line2|city|region|postal_code|country_code|title|preferred_name","labels":["页面标签或控件 name/id"],"frame_path":"可选，来自观察中的 frame_path"}
- {"kind":"select","field_key":"country_code","option":"选项标签（必须来自观察中的 options）","labels":["页面标签或控件 name/id"],"frame_path":"可选"}
- {"kind":"click","intent":"next|continue|back|previous|register|create_account|sign_up|sign_in|verify|resend|finish","labels":["页面标签或控件 name/id"],"frame_path":"可选"}
- {"kind":"wait","max_seconds":1}
- {"kind":"finish","success_marker":"注册成功后才出现的文本"}
- {"kind":"handoff","reason":"DATA_INCOMPLETE|FORM_CHANGED|CAPTCHA|MFA|SUBMISSION_UNKNOWN|TERMS_NOT_AUTHORIZED|EMAIL_AMBIGUOUS|TRUST_EXPANSION_REQUIRED|ROBOTS"}
字段填写规则：邮箱/登录名使用 login_name，确认邮箱也用 login_name；密码使用 secret，确认密码用 confirm_secret；地址逐项使用 address_line1（第一行）、address_line2（第二行）、city、region（省/州）、postal_code、country_code（下拉选择用 select，option 使用观察中的国家名称）；电话用 phone_number；单位/院系/职位用 institution_name/department/position_title；页面标签为 Title/称谓/头衔（如 Prof.、Dr.、Mr.）使用 salutation；Degree/学位使用 degree；Position/职称/职务使用 position_title。
观察中的 filled=true 表示该字段页面上已经填好了，不要重复填写。
多步注册表单每完成一步点击中间导航按钮时，intent 用 next 或 continue；只有最终创建账号/注册/完成按钮才使用 register、create_account、sign_up 或 finish。
如果页面所有必填字段都已填写（filled=true）或没有必须补充的字段，直接点击 next 或 continue 进入下一步，不要返回 DATA_INCOMPLETE。
提交后如果出现确认对话框（例如提示机构未被系统识别，询问是否继续），observation.errors 会包含弹窗文字；此时请优先点击弹窗里的 OK、Proceed、Confirm 或 Continue 按钮继续（intent 用 continue），不要点击被弹窗遮挡的页面按钮。
电话、传真、ORCID、Second Address/Secondary Address（第二地址）等非必填字段没有资料时直接跳过，不要因为缺少这些可选数据而返回 DATA_INCOMPLETE；只有必须填写且本地资料确实缺少时才返回 DATA_INCOMPLETE。
不要提供字段值、脚本或选择器。不要点击投稿、删除、购买或订阅类按钮。不要勾选条款、隐私确认或同意类复选框；遇到未勾选的必选条款/隐私/同意复选框时返回 handoff，reason 使用 TERMS_NOT_AUTHORIZED。"""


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
