"""Shared submission automation execution boundaries."""

from app.core.config import get_settings
from app.core.errors import AppError


def require_em_automation_enabled() -> None:
    if not get_settings().submission_em_automation_enabled:
        raise AppError(
            409,
            "SUBMISSION_AUTOMATION_DISABLED",
            "Editorial Manager 自动化未启用，不能创建或执行外部动作",
        )


def require_submission_automation_enabled(adapter_code: str) -> None:
    if adapter_code == "UNIVERSAL_AI":
        if not get_settings().submission_ai_automation_enabled:
            raise AppError(
                409,
                "SUBMISSION_AI_DISABLED",
                "通用 AI 投稿未启用，不能创建或执行外部动作",
            )
        return
    if adapter_code == "EDITORIAL_MANAGER":
        require_em_automation_enabled()
        return
    raise AppError(409, "ADAPTER_UNSUPPORTED", "投稿适配器不受支持")
