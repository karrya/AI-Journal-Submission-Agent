"""Bounded, non-secret automation checkpoints for registration tasks."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

CHECKPOINT_SCHEMA_VERSION: Literal[1] = 1
MAX_LIST_ITEMS = 20
MAX_COUNTER = 2
_LIST_FIELDS = ("processed_message_hashes", "used_code_hashes")
_COUNTER_FIELDS = ("pre_submit_recovery_count", "post_submit_continue_count")


class AutomationCheckpoint(BaseModel):
    schema_version: Literal[1] = CHECKPOINT_SCHEMA_VERSION
    phase: Literal["FORM", "SUBMITTED", "EMAIL_VERIFIED", "COMPLETED"] = "FORM"
    submitted_at: str | None = Field(default=None, max_length=40)
    email_verified: bool = False
    processed_message_hashes: list[str] = Field(
        default_factory=list, max_length=MAX_LIST_ITEMS
    )
    used_code_hashes: list[str] = Field(
        default_factory=list, max_length=MAX_LIST_ITEMS
    )
    pre_submit_recovery_count: int = Field(default=0, ge=0, le=MAX_COUNTER)
    post_submit_continue_count: int = Field(default=0, ge=0, le=MAX_COUNTER)


AUTOMATION_CHECKPOINT_FIELDS = frozenset(AutomationCheckpoint.model_fields)


def _bounded_items(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    items = [str(item)[:64] for item in value if item]
    return list(dict.fromkeys(items))[-MAX_LIST_ITEMS:]


def _bounded_counter(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, MAX_COUNTER))


def merge_automation_checkpoint(
    current: dict[str, Any] | None,
    update: dict[str, Any] | None,
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for source in (current, update):
        if not isinstance(source, dict):
            continue
        merged.update(
            {
                key: value
                for key, value in source.items()
                if key in AUTOMATION_CHECKPOINT_FIELDS
            }
        )
    for field in _LIST_FIELDS:
        if field in merged:
            merged[field] = _bounded_items(merged[field])
    for field in _COUNTER_FIELDS:
        if field in merged:
            merged[field] = _bounded_counter(merged[field])
    if isinstance(merged.get("submitted_at"), datetime):
        merged["submitted_at"] = merged["submitted_at"].isoformat()
    if isinstance(merged.get("submitted_at"), str):
        merged["submitted_at"] = merged["submitted_at"][:40]
    try:
        checkpoint = AutomationCheckpoint.model_validate(merged)
    except ValidationError:
        checkpoint = AutomationCheckpoint()
    return checkpoint.model_dump(mode="json")


def load_automation_checkpoint(value: dict[str, Any] | None) -> AutomationCheckpoint:
    if not isinstance(value, dict):
        return AutomationCheckpoint()
    try:
        return AutomationCheckpoint.model_validate(
            {
                key: value[key]
                for key in value
                if key in AUTOMATION_CHECKPOINT_FIELDS
            }
        )
    except ValidationError:
        return AutomationCheckpoint()


def checkpoint_submitted_at(checkpoint: dict[str, Any] | None) -> datetime | None:
    raw = (checkpoint or {}).get("submitted_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed
