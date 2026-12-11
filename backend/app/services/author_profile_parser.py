"""Deterministic, local-only parsing for one author's profile document."""

import re
import unicodedata

from app.schemas.authors import AuthorProfileImportDraft, AuthorProfileImportResponse

_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
_PASSWORD_PATTERN = re.compile(
    r"(?i)(?:密码|口令|password|passwd|pwd)\s*[:：=]\s*([^\s,;，；]+)"
)
_ORCID_PATTERN = re.compile(
    r"(?i)(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-[\dX]{4})"
)
_PHONE_PATTERN = re.compile(
    r"(?i)(?:手机号|手机号码|联系电话|电话|phone(?:\s*number)?)"
    r"\s*[:：\t]\s*(\+?[\d\s()-]+)"
)
_LABEL_PATTERN = re.compile(r"^(.{1,40}?)\s*[:：\t]\s*(.*)$")
_CHINESE_NAME_PATTERN = re.compile(r"^[㐀-鿿]{2,4}$")
_ENGLISH_NAME_PATTERN = re.compile(
    r"^[A-Za-z]+(?:\s+[A-Za-z]+){1,4}$"
)
_CJK_PATTERN = re.compile(r"[㐀-鿿]")

_LABELS = {
    "中文姓名": "display_name",
    "作者姓名": "display_name",
    "姓名": "display_name",
    "作者": "display_name",
    "英文姓名": "english_display_name",
    "英文署名": "english_display_name",
    "author name": "english_display_name",
    "english name": "english_display_name",
    "中文单位": "affiliation_zh",
    "单位": "affiliation_zh",
    "单位名称": "affiliation_zh",
    "作者单位": "affiliation_zh",
    "英文单位": "affiliation_en",
    "affiliation": "affiliation_en",
    "affiliations": "affiliation_en",
    "作者简介": "biography_auto",
    "中文简介": "biography_auto",
    "简介": "biography_auto",
    "作者介绍": "biography_auto",
    "英文简介": "biography_en",
    "author biography": "biography_en",
    "biography": "biography_en",
}
_CREDENTIAL_LABELS = {
    "邮箱",
    "邮箱信息",
    "email",
    "email address",
    "密码",
    "口令",
    "password",
    "passwd",
    "pwd",
    "orcid",
    "手机号",
    "手机号码",
    "联系电话",
    "电话",
    "phone",
    "phone number",
}
_REQUIRED_WARNINGS = (
    ("display_name", "未能识别中文姓名，请手动填写"),
    ("english_display_name", "未能识别英文署名，请手动填写"),
    ("family_name", "未能确认英文姓，请手动填写"),
    ("given_name", "未能确认英文名，请手动填写"),
    ("primary_email", "未能识别主邮箱，请手动填写"),
    ("registration_password", "未能识别投稿平台注册密码，请手动填写"),
)


def _append(values: dict[str, str], field: str, value: str) -> None:
    cleaned = value.strip()
    if not cleaned:
        return
    values[field] = "\n".join((values[field], cleaned)) if field in values else cleaned


def _is_credential_label(label: str) -> bool:
    normalized = label.strip().casefold()
    return (
        normalized in _CREDENTIAL_LABELS
        or "密码" in normalized
        or "口令" in normalized
        or "邮箱" in normalized
    )


def _first_label_index(lines: list[str]) -> int:
    for index, line in enumerate(lines):
        if _LABEL_PATTERN.match(line):
            return index
    return len(lines)


def _extract_credentials_and_identifiers(
    lines: list[str], values: dict[str, str], warnings: list[str]
) -> None:
    for line in lines:
        if "primary_email" not in values and (email := _EMAIL_PATTERN.search(line)):
            values["primary_email"] = email.group(0)
        if "registration_password" not in values and (
            password_match := _PASSWORD_PATTERN.search(line)
        ):
            values["registration_password"] = password_match.group(1).strip()
        if "orcid" not in values and (orcid := _ORCID_PATTERN.search(line)):
            values["orcid"] = orcid.group(1).upper()
        if "phone_number" not in values and (phone := _PHONE_PATTERN.search(line)):
            raw_phone = phone.group(1).strip()
            parts = raw_phone.split(maxsplit=1)
            if len(parts) == 2 and parts[0].startswith("+"):
                values["phone_country_code"] = re.sub(r"[\s()-]", "", parts[0])
                values["phone_number"] = re.sub(r"[\s()-]", "", parts[1])
            else:
                values["phone_number"] = re.sub(r"[\s()-]", "", raw_phone)
    password = values.get("registration_password")
    if password is not None and not 8 <= len(password) <= 128:
        warnings.append("投稿平台注册密码长度必须为 8–128 个字符，请手动修正")


def _without_password(value: str) -> str:
    return _PASSWORD_PATTERN.sub("", value).strip()


def _extract_ordered_prefix(lines: list[str], values: dict[str, str]) -> int:
    unrecognized = 0
    for line in lines:
        if _EMAIL_PATTERN.search(line):
            continue
        safe_line = _without_password(line)
        if not safe_line:
            continue
        if _CJK_PATTERN.search(safe_line):
            if "display_name" not in values and _CHINESE_NAME_PATTERN.fullmatch(safe_line):
                values["display_name"] = safe_line
            elif "affiliation_zh" not in values:
                values["affiliation_zh"] = safe_line
            else:
                unrecognized += 1
        elif "english_display_name" not in values and _ENGLISH_NAME_PATTERN.fullmatch(
            safe_line
        ):
            values["english_display_name"] = re.sub(r"\s+", " ", safe_line)
        elif "affiliation_en" not in values:
            values["affiliation_en"] = safe_line
        else:
            unrecognized += 1
    return unrecognized


def _extract_labeled_blocks(lines: list[str], values: dict[str, str]) -> int:
    active: str | None = None
    unrecognized = 0
    for line in lines:
        match = _LABEL_PATTERN.match(line)
        label = match.group(1).strip().casefold() if match else ""
        remainder = _without_password(match.group(2)) if match else ""
        safe_line = _without_password(line)
        if match and _is_credential_label(label):
            active = None
            continue
        field = _LABELS.get(label) if match else None
        if field is not None:
            active = field
            if field in {"display_name", "english_display_name"}:
                if remainder:
                    values[field] = remainder
                active = None
            elif field == "biography_auto":
                if remainder and "英文翻译" not in remainder:
                    target = "biography_zh" if _CJK_PATTERN.search(remainder) else "biography_en"
                    _append(values, target, remainder)
            elif remainder:
                _append(values, field, remainder)
            continue
        if match and active not in {"biography_auto", "biography_en", "biography_zh"}:
            active = None
            unrecognized += 1
            continue
        if active == "biography_auto":
            target = "biography_zh" if _CJK_PATTERN.search(safe_line) else "biography_en"
            _append(values, target, safe_line)
        elif active in {"biography_en", "biography_zh"}:
            _append(values, active, safe_line)
        elif active in {"affiliation_zh", "affiliation_en"}:
            _append(values, active, safe_line)
        else:
            unrecognized += 1
    return unrecognized


def _fill_english_name_parts(values: dict[str, str], warnings: list[str]) -> None:
    display_name = values.get("english_display_name", "").strip()
    if not display_name:
        return
    parts = display_name.split()
    if len(parts) < 2:
        warnings.append("请手动确认英文姓和英文名")
        return
    values.setdefault("family_name", parts[0])
    values.setdefault("given_name", " ".join(parts[1:]))


def parse_author_profile_text(text: str) -> AuthorProfileImportResponse:
    lines = [
        unicodedata.normalize("NFC", line.strip())
        for line in text.splitlines()
        if line.strip()
    ]
    values: dict[str, str] = {}
    warnings: list[str] = []
    _extract_credentials_and_identifiers(lines, values, warnings)
    first_label = _first_label_index(lines)
    unrecognized = _extract_ordered_prefix(lines[:first_label], values)
    unrecognized += _extract_labeled_blocks(lines[first_label:], values)
    _fill_english_name_parts(values, warnings)
    for field, message in _REQUIRED_WARNINGS:
        if not values.get(field):
            warnings.append(message)
    if unrecognized:
        warnings.append(f"有 {unrecognized} 行内容未识别，请手动检查原文")
    return AuthorProfileImportResponse(
        draft=AuthorProfileImportDraft(**values), warnings=warnings
    )
