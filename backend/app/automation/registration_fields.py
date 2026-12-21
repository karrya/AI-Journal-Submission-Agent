"""Canonical registration field semantics shared by manual and AI filling.

Each registration form uses its own names and labels.  This module keeps the
mapping in one place, split into small per-category classifiers:

* account fields (email/login name, password, confirmation)
* identity fields (salutation, given/middle/family name, display name, ORCID)
* contact fields (phone, phone country code)
* address fields (line 1/2, city, region, postal code, country)
* affiliation fields (institution, department, position)

`field_key_for_text`/`field_key_for_control` answer "which registration field
is this control?", while `local_field_values` answers "what value should be
filled into that field?" for the current registration data.
"""

from __future__ import annotations

import re
from typing import Any

from app.automation.registration_contracts import RegistrationData

_SECONDARY_ADDRESS_MARKERS = ("secondary", "alternate", "second address")

_EMAIL_EXCLUSION_MARKERS = (
    " cc ",
    "secondary",
    "alternate",
    "email2",
    "email 2",
    "email confirm2",
    "email confirm 2",
    "confirm email 2",
    "confirm email2",
)

_CHINESE_MARKERS = {
    "given_name": ("名", "名字"),
    "family_name": ("姓", "姓氏"),
    "middle_name": ("中间名",),
    "display_name": ("显示名", "昵称"),
    "salutation": ("称谓", "称呼", "前缀", "头衔"),
    "degree": ("学位", "学历"),
    "email": ("邮箱", "电子邮件", "电子邮箱", "邮件地址"),
    "password": ("密码", "口令"),
    "address_line1": ("详细地址", "通信地址", "联系地址", "街道", "地址第一行", "地址1"),
    "address_line2": ("地址第二行", "地址2"),
    "postal_code": ("邮编", "邮政编码"),
    "city": ("城市", "所在城市"),
    "region": ("省份", "省/州", "所在省份", "省", "州", "地区"),
    "country_code": ("国家", "国籍", "国家/地区"),
    "phone_number": ("电话", "手机", "联系电话"),
    "phone_country_code": ("电话国家代码", "手机区号", "国家区号"),
    "institution_name": ("单位", "机构", "学校", "所属机构", "工作单位"),
    "department": ("院系", "部门", "系"),
    "position_title": ("职称", "职务", "职位"),
    "orcid": ("开放研究者与贡献者标识",),
}

_ADDRESS_GRID_RE = re.compile(r"^address\s*([1-3])([12])$")
_NUMBERED_BLOCK_RE = re.compile(
    r"^(city|state|zip|country|phone|fax|department name|institution name)\s*([12])$"
)
_NUMBERED_BLOCK_FIELDS = {
    "city": "city",
    "state": "region",
    "zip": "postal_code",
    "country": "country_code",
    "phone": "phone_number",
    "fax": None,
    "department name": "department",
    "institution name": "institution_name",
}


def normalize_field_text(value: Any) -> str:
    """Normalize a label/name/id for tolerant matching across sites."""
    text = str(value or "")
    text = text.replace(" ", " ")
    text = " ".join(text.split()).casefold()
    text = text.replace("_", " ").replace("-", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text.rstrip(":*. ").strip()


def _contains_any(text: str, markers) -> bool:
    return any(marker in text for marker in markers)


def _is_email_excluded(normalized: str) -> bool:
    if normalized.startswith("cc"):
        return True
    if " cc " in f" {normalized} ":
        return True
    return _contains_any(normalized, _EMAIL_EXCLUSION_MARKERS)


def _email_field(normalized: str, input_type: str, autocomplete: str) -> str | None:
    if _is_email_excluded(normalized):
        return None
    email_hint = (
        input_type == "email"
        or autocomplete == "email"
        or _contains_any(
            normalized,
            ("email", "e mail", "mail address", *_CHINESE_MARKERS["email"]),
        )
    )
    if email_hint:
        return "login_name"
    if (
        _contains_any(
            normalized,
            ("username", "user name", "user id", "userid", "login name", "login"),
        )
        or normalized in {"账号", "用户名", "登录名"}
        or autocomplete == "username"
    ):
        return "login_name"
    return None


def _password_field(normalized: str, input_type: str) -> str | None:
    if (
        input_type == "password"
        or _contains_any(
            normalized,
            ("password", "passcode", "pass word", "pwd", *_CHINESE_MARKERS["password"]),
        )
    ):
        if _contains_any(
            normalized,
            ("confirm", "confirmation", "repeat", "retype", "re type", "re enter", "reenter", "again", "确认", "再次", "重复"),
        ):
            return "confirm_secret"
        return "secret"
    return None


def _address_field(normalized: str) -> str | None:
    if "email" in normalized or "e mail" in normalized or "邮箱" in normalized:
        return None
    grid = _ADDRESS_GRID_RE.match(normalized)
    if grid:
        line, block = grid.group(1), grid.group(2)
        if block != "1":
            return None
        return {"1": "address_line1", "2": "address_line2", "3": None}[line]
    numbered = _NUMBERED_BLOCK_RE.match(normalized)
    if numbered:
        name, block = numbered.group(1), numbered.group(2)
        if block != "1":
            return None
        return _NUMBERED_BLOCK_FIELDS[name]
    if (
        "address line 2" in normalized
        or "addressline2" in normalized
        or "address2" in normalized
        or "address 2" in normalized
        or "地址第二行" in normalized
    ):
        return "address_line2"
    if (
        "address line 1" in normalized
        or "addressline1" in normalized
        or "address1" in normalized
        or "address 1" in normalized
        or "address" in normalized
        or "street" in normalized
        or _contains_any(normalized, _CHINESE_MARKERS["address_line1"])
    ):
        return "address_line1"
    if _contains_any(normalized, ("postal", "zip", "postcode", *_CHINESE_MARKERS["postal_code"])):
        return "postal_code"
    if _contains_any(normalized, ("city", *_CHINESE_MARKERS["city"])):
        return "city"
    if _contains_any(normalized, ("country", *_CHINESE_MARKERS["country_code"])):
        return "country_code"
    if (
        _contains_any(normalized, ("state", "province", "region", "county"))
        or normalized in {"省", "州", "地区"}
        or _contains_any(normalized, _CHINESE_MARKERS["region"])
    ):
        return "region"
    return None


def _contact_field(normalized: str) -> str | None:
    if _contains_any(normalized, ("fax", "传真")):
        return None
    if _contains_any(
        normalized,
        ("phone country code", "phone countrycode", "dial code", "dialing code", "区号", "电话国家代码", "国家区号"),
    ):
        return "phone_country_code"
    if _contains_any(
        normalized,
        (
            "phone",
            "telephone",
            "mobile",
            "cell",
            *_CHINESE_MARKERS["phone_number"],
        ),
    ):
        return "phone_number"
    return None


def _identity_field(normalized: str, autocomplete: str) -> str | None:
    if normalized in {"title", "honorific"} or _contains_any(
        normalized,
        ("salutation", "prefix", "title prefix", *_CHINESE_MARKERS["salutation"]),
    ):
        return "salutation"
    if _contains_any(
        normalized, ("degree", "qualification", *_CHINESE_MARKERS["degree"])
    ):
        return "degree"
    if "orcid" in normalized or _contains_any(normalized, _CHINESE_MARKERS["orcid"]):
        return "orcid"
    if (
        "middle name" in normalized
        or "middlename" in normalized
        or normalized == "中间名"
    ):
        return "middle_name"
    if (
        "given" in normalized
        or "first name" in normalized
        or "firstname" in normalized
        or normalized == "名"
        or autocomplete in {"given-name", "given name"}
    ):
        return "given_name"
    if (
        "family" in normalized
        or "last name" in normalized
        or "lastname" in normalized
        or "surname" in normalized
        or normalized == "姓"
        or autocomplete in {"family-name", "family name"}
    ):
        return "family_name"
    if (
        "display name" in normalized
        or "displayname" in normalized
        or _contains_any(normalized, _CHINESE_MARKERS["display_name"])
    ):
        return "display_name"
    return None


def _affiliation_field(normalized: str) -> str | None:
    if _contains_any(normalized, ("institution", "organization", "organisation", "affiliation")):
        return "institution_name"
    if _contains_any(normalized, _CHINESE_MARKERS["institution_name"]):
        return "institution_name"
    if _contains_any(normalized, ("department", *_CHINESE_MARKERS["department"])):
        return "department"
    if _contains_any(
        normalized,
        (
            "position",
            "job title",
            "professional title",
            "academic title",
            "occupation",
            *_CHINESE_MARKERS["position_title"],
        ),
    ):
        return "position_title"
    return None


def field_key_for_text(
    text: str,
    *,
    input_type: str = "",
    autocomplete: str | None = None,
) -> str | None:
    """Map one control label/name/autocomplete to a canonical field key."""
    normalized = normalize_field_text(text)
    auto = str(autocomplete or "").strip().casefold()
    input_type = (input_type or "").casefold()

    password = _password_field(normalized, input_type)
    if password is not None:
        return password

    email = _email_field(normalized, input_type, auto)
    if email is not None:
        return email

    contact = _contact_field(normalized)
    if contact is not None:
        return contact

    address = _address_field(normalized)
    if address is not None:
        return address

    identity = _identity_field(normalized, auto)
    if identity is not None:
        return identity

    affiliation = _affiliation_field(normalized)
    if affiliation is not None:
        return affiliation

    if normalized in {"postal", "zip", "postcode"}:
        return "postal_code"
    if normalized in {"city", "town"}:
        return "city"
    if normalized in {"state", "province", "region"}:
        return "region"
    if normalized in {"country"}:
        return "country_code"
    return None


def field_key_for_control(control: Any) -> str | None:
    """Classify an observed/browser control (label + input type + autocomplete)."""
    return field_key_for_text(
        getattr(control, "label", "") or "",
        input_type=getattr(control, "input_type", "") or "",
        autocomplete=getattr(control, "autocomplete", None),
    )


def local_field_values(data: RegistrationData) -> dict[str, str]:
    """All values the automation may fill, keyed by canonical field key."""
    profile = data.profile or {}

    def value(key: str) -> str:
        return str(profile.get(key) or "")

    return {
        "given_name": value("given_name"),
        "middle_name": value("middle_name"),
        "family_name": value("family_name"),
        "display_name": value("display_name"),
        "orcid": value("orcid"),
        "salutation": value("salutation"),
        "degree": value("degree_en") or value("degree_zh"),
        "login_name": data.login_name or "",
        "secret": data.secret or "",
        "confirm_secret": data.secret or "",
        "phone_country_code": value("phone_country_code"),
        "phone_number": value("phone_number"),
        "institution_name": value("institution_name"),
        "department": value("department"),
        "position_title": value("position_title"),
        "address_line1": value("address_line1"),
        "address_line2": value("address_line2"),
        "city": value("city"),
        "region": value("region"),
        "postal_code": value("postal_code"),
        "country_code": value("country_code"),
        "title": value("title"),
        "preferred_name": value("preferred_name"),
    }
