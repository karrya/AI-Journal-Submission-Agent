"""Deterministic, local-only parsing for one author's profile document."""

import re
import unicodedata
from typing import Any

from app.schemas.authors import (
    AuthorProfileImportDraft,
    AuthorProfileImportResponse,
    validate_partial_date,
)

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
    "英文姓": "family_name",
    "family name": "family_name",
    "last name": "family_name",
    "surname": "family_name",
    "英文名": "given_name",
    "given name": "given_name",
    "first name": "given_name",
    "英文中间名": "middle_name",
    "middle name": "middle_name",
    "出生年月": "birth_date",
    "出生日期": "birth_date",
    "birth date": "birth_date",
    "date of birth": "birth_date",
    "性别": "gender",
    "gender": "gender",
    "sex": "gender",
    "民族": "ethnicity_zh",
    "ethnicity": "ethnicity_en",
    "籍贯": "native_place_zh",
    "native place": "native_place_en",
    "学位": "degree_zh",
    "degree": "degree_en",
    "职称": "professional_title_zh",
    "professional title": "professional_title_en",
    "研究方向": "research_areas_zh",
    "主要研究领域": "research_areas_zh",
    "research areas": "research_areas_en",
    "research interests": "research_areas_en",
    "中文单位": "affiliation_zh",
    "单位": "affiliation_zh",
    "单位名称": "affiliation_zh",
    "作者单位": "affiliation_zh",
    "英文单位": "affiliation_en",
    "affiliation": "affiliation_en",
    "affiliations": "affiliation_en",
    "称谓": "salutation",
    "称呼": "salutation",
    "头衔": "salutation",
    "prefix": "salutation",
    "salutation": "salutation",
    "honorific": "salutation",
    "院系": "department_zh",
    "部门": "department_zh",
    "科室": "department_zh",
    "所在院系": "department_zh",
    "department": "department_en",
    "division": "department_en",
    "地址": "address_line1",
    "详细地址": "address_line1",
    "通信地址": "address_line1",
    "联系地址": "address_line1",
    "街道地址": "address_line1",
    "address": "address_line1",
    "address line 1": "address_line1",
    "address line1": "address_line1",
    "地址（第二行）": "address_line2",
    "地址第二行": "address_line2",
    "address line 2": "address_line2",
    "address line2": "address_line2",
    "城市": "city",
    "所在城市": "city",
    "city": "city",
    "省": "region",
    "州": "region",
    "省份": "region",
    "省/州": "region",
    "所在省份": "region",
    "province": "region",
    "state": "region",
    "state/province": "region",
    "region": "region",
    "邮编": "postal_code",
    "邮政编码": "postal_code",
    "postal code": "postal_code",
    "postcode": "postal_code",
    "zip": "postal_code",
    "zip code": "postal_code",
    "国家": "country_code",
    "国籍": "country_code",
    "国家/地区": "country_code",
    "country": "country_code",
    "country/region": "country_code",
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
_NON_AUTHOR_LABELS = {
    "期刊",
    "选题",
    "稿件题目",
    "稿件标题",
    "manuscript title",
}
_GENDER_VALUES = {
    "男": "male",
    "male": "male",
    "女": "female",
    "female": "female",
    "其他": "other",
    "other": "other",
    "非二元": "other",
    "non-binary": "other",
    "nonbinary": "other",
}
_MONTHS = {
    month: str(index)
    for index, month in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}
_NAME_FIELDS = {"display_name", "english_display_name", "family_name", "given_name", "middle_name"}
_SALUTATION_VALUES = {
    "prof": "Prof.",
    "prof.": "Prof.",
    "professor": "Prof.",
    "教授": "Prof.",
    "副教授": "Prof.",
    "助理教授": "Prof.",
    "dr": "Dr.",
    "dr.": "Dr.",
    "doctor": "Dr.",
    "博士": "Dr.",
    "mr": "Mr.",
    "mr.": "Mr.",
    "先生": "Mr.",
    "ms": "Ms.",
    "ms.": "Ms.",
    "女士": "Ms.",
    "mrs": "Mrs.",
    "mrs.": "Mrs.",
    "夫人": "Mrs.",
    "miss": "Miss",
    "小姐": "Miss",
    "mx": "Mx.",
    "mx.": "Mx.",
}
_COUNTRY_CODES = {
    "china": "CN", "中国": "CN", "中华人民共和国": "CN",
    "united states": "US", "united states of america": "US", "usa": "US", "us": "US", "美国": "US",
    "united kingdom": "GB", "uk": "GB", "england": "GB", "英国": "GB",
    "canada": "CA", "加拿大": "CA",
    "australia": "AU", "澳大利亚": "AU", "澳洲": "AU",
    "japan": "JP", "日本": "JP",
    "south korea": "KR", "korea": "KR", "韩国": "KR",
    "singapore": "SG", "新加坡": "SG",
    "germany": "DE", "德国": "DE",
    "france": "FR", "法国": "FR",
    "italy": "IT", "意大利": "IT",
    "spain": "ES", "西班牙": "ES",
    "netherlands": "NL", "荷兰": "NL",
    "sweden": "SE", "瑞典": "SE",
    "switzerland": "CH", "瑞士": "CH",
    "belgium": "BE", "比利时": "BE",
    "austria": "AT", "奥地利": "AT",
    "denmark": "DK", "丹麦": "DK",
    "norway": "NO", "挪威": "NO",
    "finland": "FI", "芬兰": "FI",
    "ireland": "IE", "爱尔兰": "IE",
    "new zealand": "NZ", "新西兰": "NZ",
    "india": "IN", "印度": "IN",
    "brazil": "BR", "巴西": "BR",
    "mexico": "MX", "墨西哥": "MX",
    "russia": "RU", "俄罗斯": "RU",
    "poland": "PL", "波兰": "PL",
    "portugal": "PT", "葡萄牙": "PT",
    "turkey": "TR", "土耳其": "TR",
    "saudi arabia": "SA", "沙特": "SA", "沙特阿拉伯": "SA",
    "uae": "AE", "united arab emirates": "AE", "阿联酋": "AE",
    "south africa": "ZA", "南非": "ZA",
    "malaysia": "MY", "马来西亚": "MY",
    "thailand": "TH", "泰国": "TH",
    "vietnam": "VN", "越南": "VN",
    "indonesia": "ID", "印度尼西亚": "ID", "印尼": "ID",
    "philippines": "PH", "菲律宾": "PH",
    "pakistan": "PK", "巴基斯坦": "PK",
    "bangladesh": "BD", "孟加拉国": "BD",
    "egypt": "EG", "埃及": "EG",
    "israel": "IL", "以色列": "IL",
    "greece": "GR", "希腊": "GR",
    "czech republic": "CZ", "czechia": "CZ", "捷克": "CZ",
    "hungary": "HU", "匈牙利": "HU",
    "romania": "RO", "罗马尼亚": "RO",
    "ukraine": "UA", "乌克兰": "UA",
    "argentina": "AR", "阿根廷": "AR",
    "chile": "CL", "智利": "CL",
    "colombia": "CO", "哥伦比亚": "CO",
    "taiwan": "TW", "台湾": "TW",
    "hong kong": "HK", "香港": "HK",
    "macau": "MO", "macao": "MO", "澳门": "MO",
}
_EXTENDED_TEXT_FIELDS = (
    "ethnicity_zh",
    "ethnicity_en",
    "native_place_zh",
    "native_place_en",
    "degree_zh",
    "degree_en",
    "professional_title_zh",
    "professional_title_en",
)
_REQUIRED_WARNINGS = (
    ("display_name", "未能识别中文姓名，请手动填写"),
    ("english_display_name", "未能识别英文署名，请手动填写"),
    ("family_name", "未能确认英文姓，请手动填写"),
    ("given_name", "未能确认英文名，请手动填写"),
    ("primary_email", "未能识别主邮箱，请手动填写"),
    ("registration_password", "未能识别投稿平台注册密码，请手动填写"),
)


class _Warnings:
    def __init__(self) -> None:
        self.messages: list[str] = []
        self.fields: list[str] = []

    def add(self, message: str, *fields: str) -> None:
        self.messages.append(message)
        for field in fields:
            if field not in self.fields:
                self.fields.append(field)


def _append(values: dict[str, Any], field: str, value: str) -> None:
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


def _label(line: str) -> str:
    match = _LABEL_PATTERN.match(line)
    return match.group(1).strip().casefold() if match else ""


def _is_non_author_line(line: str) -> bool:
    return _label(line) in _NON_AUTHOR_LABELS


def _first_label_index(lines: list[str]) -> int:
    for index, line in enumerate(lines):
        label = _label(line)
        if label in _LABELS or _is_credential_label(label):
            return index
    return len(lines)


def _extract_credentials_and_identifiers(
    lines: list[str], values: dict[str, Any], warnings: _Warnings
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
        warnings.add("投稿平台注册密码长度必须为 8–128 个字符，请手动修正", "registration_password")


def _without_password(value: str) -> str:
    return _PASSWORD_PATTERN.sub("", value).strip()


def _extract_ordered_prefix(lines: list[str], values: dict[str, Any]) -> int:
    unrecognized = 0
    for line in lines:
        if _is_non_author_line(line):
            continue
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


def _extract_labeled_blocks(lines: list[str], values: dict[str, Any]) -> int:
    active: str | None = None
    unrecognized = 0
    for line in lines:
        if _is_non_author_line(line):
            continue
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
            if field in _NAME_FIELDS:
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
        if match and active not in {
            "biography_auto",
            "biography_en",
            "biography_zh",
            "research_areas_zh",
            "research_areas_en",
        }:
            active = None
            unrecognized += 1
            continue
        if active == "biography_auto":
            target = "biography_zh" if _CJK_PATTERN.search(safe_line) else "biography_en"
            _append(values, target, safe_line)
        elif active in {"biography_en", "biography_zh"}:
            _append(values, active, safe_line)
        elif active in {
            "affiliation_zh",
            "affiliation_en",
            "research_areas_zh",
            "research_areas_en",
        }:
            _append(values, active, safe_line)
        else:
            unrecognized += 1
    return unrecognized


def _fill_english_name_parts(values: dict[str, Any], warnings: _Warnings) -> None:
    display_name = values.get("english_display_name", "").strip()
    has_family = bool(values.get("family_name"))
    has_given = bool(values.get("given_name"))
    if not display_name:
        return
    parts = display_name.split()
    if has_family and has_given:
        middle = str(values.get("middle_name") or "").split()
        if middle:
            for index in range(len(parts) - len(middle) + 1):
                if parts[index : index + len(middle)] == middle:
                    del parts[index : index + len(middle)]
                    break
        if len(parts) >= 2 and (
            values["family_name"] != parts[0]
            or values["given_name"] != " ".join(parts[1:])
        ):
            warnings.add(
                "英文姓名部件与全名顺序不一致，请确认英文姓和英文名",
                "english_display_name", "family_name", "given_name",
            )
        return
    if has_family or has_given:
        warnings.add(
                "英文姓或英文名只有一项明确值，请手动补齐并确认",
                "family_name", "given_name",
            )
        return
    if len(parts) < 2:
        warnings.add(
            "请手动确认英文姓和英文名",
            "english_display_name", "family_name", "given_name",
        )
        return
    values["family_name"] = parts[0]
    values["given_name"] = " ".join(parts[1:])
    warnings.add(
        "英文姓名部件来自全名位置候选，请确认英文姓和英文名",
        "english_display_name", "family_name", "given_name",
    )


def _normalize_gender(value: str) -> str | None:
    cleaned = value.strip().strip(".,;:!?，。；：").casefold()
    return _GENDER_VALUES.get(cleaned)


def _biography_gender(text: str, language: str) -> str | None:
    if language == "zh":
        match = re.search(
            r"(?:^|[，,]\s*|[（(][^）)\n]{1,40}[）)]\s*[，,]\s*)"
            r"(其他|非二元|男|女)(?=\s*[，,。；;]|$)",
            text,
        )
    else:
        match = re.search(
            r"\(\s*born\s+[^)\n]+\)\s*,\s*"
            r"(non[- ]?binary|male|female|other)\b",
            text,
            flags=re.IGNORECASE,
        )
    return _normalize_gender(match.group(1)) if match else None


def _resolve_gender(values: dict[str, Any], warnings: _Warnings) -> None:
    candidates: list[str] = []
    explicit = values.pop("gender", None)
    if explicit:
        normalized = _normalize_gender(str(explicit))
        if normalized is None:
            warnings.add("无法识别性别，请手动选择", "gender")
        else:
            candidates.append(normalized)
    for field, language in (("biography_zh", "zh"), ("biography_en", "en")):
        biography = values.get(field)
        if biography:
            candidate = _biography_gender(str(biography), language)
            if candidate:
                candidates.append(candidate)
    distinct = list(dict.fromkeys(candidates))
    if len(distinct) > 1:
        warnings.add("中英文性别冲突，请手动确认", "gender")
        return
    if distinct:
        values["gender"] = distinct[0]


def _normalize_birth_date(value: str) -> str | None:
    cleaned = value.strip().strip(".,;，；")
    match = re.fullmatch(
        r"(\d{4})(?:[.\-/年](\d{1,2})月?(?:[.\-/月](\d{1,2})日?)?)?",
        cleaned,
    )
    if match is None:
        english = re.fullmatch(
            r"(?:born\s+)?([A-Za-z]+)\s+(\d{4})",
            cleaned,
            flags=re.IGNORECASE,
        )
        if english is None or english.group(1).casefold() not in _MONTHS:
            return None
        year = english.group(2)
        month = _MONTHS[english.group(1).casefold()]
        day = None
    else:
        year, month, day = match.groups()
    normalized = year
    if month:
        normalized += f"-{int(month):02d}"
    if day:
        normalized += f"-{int(day):02d}"
    try:
        return validate_partial_date(normalized)
    except ValueError:
        return None


def _biography_birth_date(text: str, language: str) -> str | None:
    if language == "zh":
        match = re.search(
            r"[（(]\s*(\d{4}(?:[.\-/年]\d{1,2}月?"
            r"(?:[.\-/月]\d{1,2}日?)?)?)\s*[-—–]?\s*[）)]",
            text,
        )
    else:
        match = re.search(
            r"\bborn\s+(?:on\s+)?([A-Za-z]+\s+\d{4}|\d{4})",
            text,
            flags=re.IGNORECASE,
        )
    return _normalize_birth_date(match.group(1)) if match else None


def _resolve_birth_date(values: dict[str, Any], warnings: _Warnings) -> None:
    candidates: list[str] = []
    explicit = values.pop("birth_date", None)
    if explicit:
        normalized = _normalize_birth_date(str(explicit))
        if normalized is None:
            warnings.add("出生日期格式无法识别，请手动填写", "birth_date")
        else:
            candidates.append(normalized)
    for field, language in (("biography_zh", "zh"), ("biography_en", "en")):
        biography = values.get(field)
        if biography:
            candidate = _biography_birth_date(str(biography), language)
            if candidate:
                candidates.append(candidate)
    distinct = list(dict.fromkeys(candidates))
    if len(distinct) > 1:
        warnings.add("中英文出生日期冲突，请手动确认", "birth_date")
        return
    if distinct:
        values["birth_date"] = distinct[0]


def _search_value(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    return match.group(1).strip() if match else None


def _extract_extended_text_fields(values: dict[str, Any]) -> None:
    zh = str(values.get("biography_zh") or "")
    en = str(values.get("biography_en") or "")
    zh_prefix = re.split(r"(?:主要研究领域|主要研究方向|研究方向)", zh, maxsplit=1)[0]
    candidates = {
        "ethnicity_zh": _search_value(
            r"(?:其他|非二元|男|女)\s*[，,]\s*([^，,。；;\n]{1,30})\s*(?=[，,])",
            zh_prefix,
        ),
        "ethnicity_en": _search_value(
            r"(?:non[- ]?binary|male|female|other)\s*,\s*"
            r"([A-Za-z][A-Za-z -]{0,40}?)\s+ethnicity\b",
            en,
        ),
        "native_place_zh": _search_value(
            r"(?:^|[，,])\s*([^，,。；;（）()\n]{1,40}?)人\s*(?=[，,。；;]|$)",
            zh_prefix,
        ),
        "native_place_en": _search_value(r"\bnative of\s+([^\n.]+?)(?=\.|$)", en),
        "degree_zh": _search_value(
            r"(?:^|[，,。；;])\s*(博士后|博士|硕士|学士)\s*(?=[，,。；;]|$)",
            zh_prefix,
        ),
        "degree_en": _search_value(
            r"\b(?:holds?|with)\s+(?:a\s+|an\s+)?"
            r"((?:bachelor|master)'?s(?:\s+degree)?|doctorate|doctoral\s+degree|PhD)\b",
            en,
        ),
        "professional_title_zh": _search_value(
            r"(?:^|[，,。；;])\s*"
            r"(副教授|助理教授|教授|副研究员|研究员|副主任医师|主任医师|"
            r"高级工程师|工程师|讲师)\s*(?=[，,。；;]|$)",
            zh_prefix,
        ),
        "professional_title_en": _search_value(
            r"\b(?:is|as)\s+(?:an?\s+)?"
            r"(associate professor|assistant professor|professor|lecturer|"
            r"researcher|senior engineer|engineer)\b",
            en,
        ),
    }
    for field in _EXTENDED_TEXT_FIELDS:
        if not values.get(field) and candidates[field]:
            values[field] = candidates[field]


def _research_areas(
    value: Any, language: str, *, require_marker: bool = False
) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").strip()
    if not text:
        return []
    if language == "zh":
        match = re.search(
            r"(?:主要研究领域|主要研究方向|研究方向)\s*(?:为|是|：|:)\s*(.+)",
            text,
        )
    else:
        match = re.search(
            r"\b(?:main research areas|research areas|research interests)"
            r"\s*(?:include|are|is)\s*(.+)",
            text,
            flags=re.IGNORECASE,
        )
    if match is None and require_marker:
        return []
    raw = match.group(1) if match else text
    items = []
    for item in re.split(r"[、；;，,\n]", raw):
        cleaned = re.sub(r"^as well as\s+", "", item.strip(), flags=re.IGNORECASE)
        cleaned = cleaned.strip(" \t.。")
        if cleaned:
            items.append(cleaned)
    return items


def _normalize_salutation(value: Any) -> str | None:
    cleaned = str(value or "").strip().strip(".,;:!?，。；：").casefold()
    if not cleaned:
        return None
    direct = _SALUTATION_VALUES.get(cleaned)
    if direct:
        return direct
    if "教授" in cleaned or "professor" in cleaned:
        return "Prof."
    if "博士" in cleaned or "doctor" in cleaned or "phd" in cleaned:
        return "Dr."
    if cleaned in {"mrs", "mrs."} or "夫人" in cleaned:
        return "Mrs."
    if "小姐" in cleaned:
        return "Miss"
    if "女士" in cleaned or cleaned in {"ms", "ms."}:
        return "Ms."
    if "先生" in cleaned or cleaned in {"mr", "mr."}:
        return "Mr."
    if "非二元" in cleaned or cleaned in {"mx", "mx."}:
        return "Mx."
    return None


def _normalize_country(value: Any) -> str | None:
    cleaned = str(value or "").strip().strip(".,;，。；")
    if not cleaned:
        return None
    if re.fullmatch(r"[A-Za-z]{2}", cleaned):
        return cleaned.upper()
    return _COUNTRY_CODES.get(cleaned.casefold())


def _derive_salutation(values: dict[str, Any]) -> None:
    if values.get("salutation"):
        return
    title = " ".join(
        str(values.get(key) or "")
        for key in ("professional_title_en", "professional_title_zh")
    ).casefold()
    degree = " ".join(
        str(values.get(key) or "")
        for key in ("degree_en", "degree_zh")
    ).casefold()
    if "professor" in title or "教授" in title:
        values["salutation"] = "Prof."
    elif "doctor" in degree or "phd" in degree or "博士" in degree:
        values["salutation"] = "Dr."
    elif values.get("gender") == "female":
        values["salutation"] = "Ms."
    elif values.get("gender") == "male":
        values["salutation"] = "Mr."


def _split_affiliation_segments(text: str) -> list[str]:
    return [
        segment.strip().strip(".,;，。；")
        for segment in re.split(r"[,，;；]", text)
        if segment.strip().strip(".,;，。；")
    ]


def _extract_affiliation_contact(values: dict[str, Any]) -> None:
    for field, language in (("affiliation_en", "en"), ("affiliation_zh", "zh")):
        affiliation = values.get(field)
        if not affiliation:
            continue
        segments = _split_affiliation_segments(str(affiliation))
        if not segments:
            continue
        country_segment = segments[-1]
        country_code = _normalize_country(country_segment)
        if country_code and country_segment.casefold() in _COUNTRY_CODES:
            values.setdefault("country_code", country_code)
            segments = segments[:-1]
        postcode_index = next(
            (
                index
                for index, segment in enumerate(segments)
                if re.search(r"\b\d{5,6}\b", segment)
            ),
            None,
        )
        if postcode_index is not None:
            segment = segments[postcode_index]
            match = re.search(r"\b(\d{5,6})\b", segment)
            if match:
                values.setdefault("postal_code", match.group(1))
                remainder = (segment[: match.start()] + " " + segment[match.end():]).strip(" ,，")
                tokens = [token for token in re.split(r"\s+", remainder) if token]
                if len(tokens) == 2:
                    values.setdefault("region", tokens[0])
                    values.setdefault("city", tokens[1])
                elif len(tokens) == 1:
                    values.setdefault("region", tokens[0])
                    if postcode_index > 0:
                        values.setdefault("city", segments[postcode_index - 1])
        department_field = "department_en" if language == "en" else "department_zh"
        for segment in segments:
            lowered = segment.casefold()
            if (
                any(
                    marker in lowered
                    for marker in (
                        "school",
                        "college",
                        "department",
                        "faculty",
                        "division",
                    )
                )
                or any(marker in segment for marker in ("学院", "系", "部门", "研究院"))
            ):
                values.setdefault(department_field, segment)
                break


def _extract_extended_profile(values: dict[str, Any], warnings: _Warnings) -> None:
    _resolve_gender(values, warnings)
    _resolve_birth_date(values, warnings)
    _extract_extended_text_fields(values)
    if values.get("salutation"):
        normalized = _normalize_salutation(values["salutation"])
        if normalized:
            values["salutation"] = normalized
        else:
            values.pop("salutation", None)
            warnings.add("无法识别称谓/Prefix，请手动选择", "salutation")
    if values.get("country_code"):
        normalized = _normalize_country(values["country_code"])
        if normalized:
            values["country_code"] = normalized
        else:
            values.pop("country_code", None)
            warnings.add("无法识别国家/地区，请手动填写两位国家代码", "country_code")
    _extract_affiliation_contact(values)
    _derive_salutation(values)
    for field, language in (
        ("research_areas_zh", "zh"),
        ("research_areas_en", "en"),
    ):
        explicit = values.get(field)
        biography = values.get(f"biography_{language}")
        areas = (
            _research_areas(explicit, language)
            if explicit
            else _research_areas(biography, language, require_marker=True)
        )
        if areas:
            values[field] = areas
        elif field in values:
            values.pop(field)


def parse_author_profile_text(text: str) -> AuthorProfileImportResponse:
    lines = [
        unicodedata.normalize("NFC", line.strip())
        for line in text.splitlines()
        if line.strip()
    ]
    values: dict[str, Any] = {}
    warnings = _Warnings()
    _extract_credentials_and_identifiers(lines, values, warnings)
    first_label = _first_label_index(lines)
    unrecognized = _extract_ordered_prefix(lines[:first_label], values)
    unrecognized += _extract_labeled_blocks(lines[first_label:], values)
    _fill_english_name_parts(values, warnings)
    _extract_extended_profile(values, warnings)
    for field, message in _REQUIRED_WARNINGS:
        if not values.get(field):
            warnings.add(message, field)
    registration_fields = (
        ("salutation", "称谓/Prefix"),
        ("phone_number", "手机号"),
        ("address_line1", "详细地址"),
        ("city", "城市"),
        ("region", "省/州"),
        ("postal_code", "邮编"),
        ("country_code", "国家/地区"),
    )
    missing_registration = [
        (field, label)
        for field, label in registration_fields
        if not values.get(field)
    ]
    if missing_registration:
        warnings.add(
            "未能识别投稿注册所需的联系信息："
            + "、".join(label for _, label in missing_registration)
            + "，请手动补齐",
            *(field for field, _ in missing_registration),
        )
    if unrecognized:
        warnings.add(f"有 {unrecognized} 行内容未识别，请手动检查原文")
    return AuthorProfileImportResponse(
        draft=AuthorProfileImportDraft(**values),
        warnings=warnings.messages,
        warning_fields=warnings.fields,
    )
