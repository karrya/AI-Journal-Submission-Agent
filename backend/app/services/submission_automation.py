"""Shared Editorial Manager automation execution boundary."""

from app.core.config import get_settings
from app.core.errors import AppError


def require_em_automation_enabled() -> None:
    if not get_settings().submission_em_automation_enabled:
        raise AppError(
            409,
            "SUBMISSION_AUTOMATION_DISABLED",
            "Editorial Manager 自动化未启用，不能创建或执行外部动作",
        )
