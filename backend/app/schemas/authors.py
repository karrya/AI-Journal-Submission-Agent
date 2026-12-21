import re
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.common import (
    InputModel,
    OutputModel,
    Page,
    SecureUrl,
    require_update_fields,
)

PermissionCode = Literal[
    "manuscript:read",
    "manuscript:create",
    "manuscript:update",
    "manuscript:file:manage",
    "author:profile:read",
    "author:email:read",
    "author:phone:read",
    "author:address:read",
    "author:profile:update",
    "account:register",
]


def require_timezone_awareness(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("授权日期时间必须包含时区信息")
    return value


AwareDatetime = Annotated[datetime, AfterValidator(require_timezone_awareness)]


def validate_partial_date(value: str) -> str:
    if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value) is None:
        raise ValueError("出生日期必须使用 YYYY、YYYY-MM 或 YYYY-MM-DD 格式")
    try:
        parts = [int(part) for part in value.split("-")]
        date(*(parts + [1, 1])[:3])
    except ValueError:
        raise ValueError("出生日期不是有效的日历日期") from None
    return value


PartialDate = Annotated[str, AfterValidator(validate_partial_date)]
Gender = Literal["male", "female", "other"]
ResearchArea = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
]


def normalize_orcid(value: str) -> str:
    match = re.fullmatch(
        r"(?:https://orcid\.org/)?(\d{4}-\d{4}-\d{4}-[\dX]{4})",
        value,
        flags=re.IGNORECASE,
    )
    if match is None:
        raise ValueError("ORCID（开放研究者与贡献者标识）格式无效")
    orcid = match.group(1).upper()
    digits = orcid.replace("-", "")
    total = 0
    for digit in digits[:15]:
        total = (total + int(digit)) * 2
    check_value = (12 - total % 11) % 11
    check_character = "X" if check_value == 10 else str(check_value)
    if digits[-1] != check_character:
        raise ValueError("ORCID（开放研究者与贡献者标识）校验位无效")
    return orcid


Orcid = Annotated[str, AfterValidator(normalize_orcid)]

Salutation = Literal["Prof.", "Dr.", "Mr.", "Ms.", "Mrs.", "Miss", "Mx."]


def normalize_country_code(value: str) -> str:
    cleaned = value.strip().upper()
    if re.fullmatch(r"[A-Z]{2}", cleaned) is None:
        raise ValueError("国家/地区代码必须为两位字母代码，例如 CN、US")
    return cleaned


CountryCode = Annotated[str, AfterValidator(normalize_country_code)]


class AlternateName(InputModel):
    language: str | None = Field(default=None, max_length=32)
    given_name: str | None = Field(default=None, max_length=128)
    middle_name: str | None = Field(default=None, max_length=128)
    family_name: str | None = Field(default=None, max_length=128)
    display_name: str | None = Field(default=None, max_length=255)


class AuthorCreate(InputModel):
    given_name: str | None = Field(default=None, max_length=128)
    middle_name: str | None = Field(default=None, max_length=128)
    family_name: str | None = Field(default=None, max_length=128)
    display_name: str = Field(min_length=1, max_length=255)
    alternate_names: list[AlternateName] = Field(default_factory=list, max_length=20)
    orcid: Orcid | None = None
    phone_country_code: str | None = Field(default=None, max_length=16)
    phone_number: str | None = Field(default=None, max_length=32)
    status: Literal["active", "inactive"] = "active"
    notes: str | None = None
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    birth_date: PartialDate | None = Field(default=None, max_length=10)
    gender: Gender | None = Field(default=None, max_length=32)
    ethnicity_zh: str | None = Field(default=None, max_length=64)
    ethnicity_en: str | None = Field(default=None, max_length=64)
    native_place_zh: str | None = Field(default=None, max_length=255)
    native_place_en: str | None = Field(default=None, max_length=255)
    degree_zh: str | None = Field(default=None, max_length=128)
    degree_en: str | None = Field(default=None, max_length=128)
    professional_title_zh: str | None = Field(default=None, max_length=128)
    professional_title_en: str | None = Field(default=None, max_length=128)
    salutation: Salutation | None = None
    department_zh: str | None = Field(default=None, max_length=255)
    department_en: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: CountryCode | None = None
    research_areas_zh: list[ResearchArea] = Field(default_factory=list)
    research_areas_en: list[ResearchArea] = Field(default_factory=list)
    confirm_identity_change: Literal[True]


class AuthorUpdate(InputModel):
    given_name: str | None = Field(default=None, max_length=128)
    middle_name: str | None = Field(default=None, max_length=128)
    family_name: str | None = Field(default=None, max_length=128)
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    alternate_names: list[AlternateName] | None = Field(default=None, max_length=20)
    orcid: Orcid | None = None
    phone_country_code: str | None = Field(default=None, max_length=16)
    phone_number: str | None = Field(default=None, max_length=32)
    status: Literal["active", "inactive"] | None = None
    notes: str | None = None
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    birth_date: PartialDate | None = Field(default=None, max_length=10)
    gender: Gender | None = Field(default=None, max_length=32)
    ethnicity_zh: str | None = Field(default=None, max_length=64)
    ethnicity_en: str | None = Field(default=None, max_length=64)
    native_place_zh: str | None = Field(default=None, max_length=255)
    native_place_en: str | None = Field(default=None, max_length=255)
    degree_zh: str | None = Field(default=None, max_length=128)
    degree_en: str | None = Field(default=None, max_length=128)
    professional_title_zh: str | None = Field(default=None, max_length=128)
    professional_title_en: str | None = Field(default=None, max_length=128)
    salutation: Salutation | None = None
    department_zh: str | None = Field(default=None, max_length=255)
    department_en: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: CountryCode | None = None
    research_areas_zh: list[ResearchArea] | None = None
    research_areas_en: list[ResearchArea] | None = None
    confirm_identity_change: Literal[True]

    @model_validator(mode="after")
    def require_change(self):
        require_update_fields(self, {"confirm_identity_change"})
        return self


class AuthorResponse(OutputModel):
    id: UUID
    given_name: str | None = Field(default=None, max_length=128)
    middle_name: str | None = Field(default=None, max_length=128)
    family_name: str | None = Field(default=None, max_length=128)
    display_name: str = Field(max_length=255)
    alternate_names: list[AlternateName] = Field(default_factory=list, max_length=20)
    orcid: Orcid | None = None
    phone_country_code: str | None = Field(default=None, max_length=16)
    phone_number: str | None = Field(default=None, max_length=32)
    status: Literal["active", "inactive"]
    notes: str | None = None
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    birth_date: PartialDate | None = Field(default=None, max_length=10)
    gender: Gender | None = Field(default=None, max_length=32)
    ethnicity_zh: str | None = Field(default=None, max_length=64)
    ethnicity_en: str | None = Field(default=None, max_length=64)
    native_place_zh: str | None = Field(default=None, max_length=255)
    native_place_en: str | None = Field(default=None, max_length=255)
    degree_zh: str | None = Field(default=None, max_length=128)
    degree_en: str | None = Field(default=None, max_length=128)
    professional_title_zh: str | None = Field(default=None, max_length=128)
    professional_title_en: str | None = Field(default=None, max_length=128)
    salutation: Salutation | None = None
    department_zh: str | None = Field(default=None, max_length=255)
    department_en: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: CountryCode | None = None
    research_areas_zh: list[ResearchArea] = Field(default_factory=list)
    research_areas_en: list[ResearchArea] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AuthorProfileFields(InputModel):
    display_name: str = Field(min_length=1, max_length=255)
    english_display_name: str = Field(min_length=1, max_length=255)
    given_name: str = Field(min_length=1, max_length=128)
    middle_name: str | None = Field(default=None, max_length=128)
    family_name: str = Field(min_length=1, max_length=128)
    orcid: Orcid | None = None
    phone_country_code: str | None = Field(default=None, max_length=16)
    phone_number: str | None = Field(default=None, max_length=32)
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    birth_date: PartialDate | None = Field(default=None, max_length=10)
    gender: Gender | None = Field(default=None, max_length=32)
    ethnicity_zh: str | None = Field(default=None, max_length=64)
    ethnicity_en: str | None = Field(default=None, max_length=64)
    native_place_zh: str | None = Field(default=None, max_length=255)
    native_place_en: str | None = Field(default=None, max_length=255)
    degree_zh: str | None = Field(default=None, max_length=128)
    degree_en: str | None = Field(default=None, max_length=128)
    professional_title_zh: str | None = Field(default=None, max_length=128)
    professional_title_en: str | None = Field(default=None, max_length=128)
    salutation: Salutation | None = None
    department_zh: str | None = Field(default=None, max_length=255)
    department_en: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: CountryCode | None = None
    research_areas_zh: list[ResearchArea] = Field(default_factory=list)
    research_areas_en: list[ResearchArea] = Field(default_factory=list)
    notes: str | None = None
    status: Literal["active", "inactive"] = "active"
    primary_email: EmailStr
    email_authorized: bool = False

    @field_validator(
        "display_name", "english_display_name", "given_name", "family_name"
    )
    @classmethod
    def require_nonblank_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("姓名不能为空")
        return cleaned


class AuthorProfileCreate(AuthorProfileFields):
    registration_password: str = Field(min_length=8, max_length=128)
    confirm_identity_change: Literal[True]
    confirm_email_binding: Literal[True]


class AuthorProfileUpdate(AuthorProfileFields):
    registration_password: str | None = Field(
        default=None, min_length=8, max_length=128
    )
    confirm_identity_change: Literal[True]
    confirm_email_binding: Literal[True]


class AuthorProfileResponse(AuthorResponse):
    english_display_name: str | None = None
    primary_email: str | None = None
    email_verification_status: Literal["unverified", "verified"] | None = None
    email_authorization_status: Literal[
        "unconfirmed", "authorized", "revoked"
    ] | None = None
    registration_password_set: bool


class AuthorProfileImportDraft(OutputModel):
    display_name: str | None = None
    english_display_name: str | None = None
    given_name: str | None = None
    middle_name: str | None = None
    family_name: str | None = None
    orcid: str | None = None
    phone_country_code: str | None = None
    phone_number: str | None = None
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    birth_date: PartialDate | None = Field(default=None, max_length=10)
    gender: Gender | None = Field(default=None, max_length=32)
    ethnicity_zh: str | None = Field(default=None, max_length=64)
    ethnicity_en: str | None = Field(default=None, max_length=64)
    native_place_zh: str | None = Field(default=None, max_length=255)
    native_place_en: str | None = Field(default=None, max_length=255)
    degree_zh: str | None = Field(default=None, max_length=128)
    degree_en: str | None = Field(default=None, max_length=128)
    professional_title_zh: str | None = Field(default=None, max_length=128)
    professional_title_en: str | None = Field(default=None, max_length=128)
    salutation: Salutation | None = None
    department_zh: str | None = Field(default=None, max_length=255)
    department_en: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: CountryCode | None = None
    research_areas_zh: list[ResearchArea] | None = None
    research_areas_en: list[ResearchArea] | None = None
    primary_email: str | None = None
    registration_password: str | None = None


class AuthorProfileImportResponse(OutputModel):
    draft: AuthorProfileImportDraft
    warnings: list[str]
    warning_fields: list[str] = Field(default_factory=list)


class AuthorRegistrationPasswordSet(InputModel):
    password: str = Field(min_length=8, max_length=128)


class AuthorRegistrationPasswordStatus(OutputModel):
    set: bool


class AuthorRegistrationPasswordReveal(OutputModel):
    password: str


AuthorPage = Page[AuthorResponse]


class EmailCreate(InputModel):
    email: EmailStr = Field(max_length=254)
    purpose: Literal["communication", "registration", "backup", "institutional"] = "communication"
    is_primary: bool = False
    confirm_email_binding: Literal[True]


class EmailUpdate(InputModel):
    email: EmailStr | None = Field(default=None, max_length=254)
    purpose: Literal["communication", "registration", "backup", "institutional"] | None = None
    is_primary: bool | None = None
    confirm_email_binding: Literal[True] | None = None
    verification_status: Literal["unverified", "verified"] | None = None
    authorization_status: Literal["unconfirmed", "authorized", "revoked"] | None = None

    @model_validator(mode="after")
    def validate_change(self):
        require_update_fields(self, {"confirm_email_binding"})
        if "email" in self.model_fields_set and self.confirm_email_binding is not True:
            raise ValueError("修改邮箱时必须明确确认邮箱绑定关系")
        return self


class EmailResponse(OutputModel):
    id: UUID
    author_id: UUID
    email: EmailStr = Field(max_length=254)
    normalized_email: EmailStr = Field(max_length=254)
    purpose: Literal["communication", "registration", "backup", "institutional"]
    is_primary: bool
    verification_status: Literal["unverified", "verified"]
    authorization_status: Literal["unconfirmed", "authorized", "revoked"]
    created_at: datetime
    updated_at: datetime


EmailPage = Page[EmailResponse]


class InstitutionCreate(InputModel):
    name: str = Field(min_length=1, max_length=255)
    institution_type: str | None = Field(default=None, max_length=32)
    website_url: SecureUrl | None = Field(default=None, max_length=1024)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class InstitutionUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    institution_type: str | None = Field(default=None, max_length=32)
    website_url: SecureUrl | None = Field(default=None, max_length=1024)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")

    @model_validator(mode="after")
    def require_change(self):
        require_update_fields(self)
        return self


class InstitutionSummaryResponse(OutputModel):
    id: UUID
    name: str = Field(max_length=255)
    institution_type: str | None = Field(default=None, max_length=32)
    website_url: SecureUrl | None = Field(default=None, max_length=1024)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    city: str | None = Field(default=None, max_length=128)


class InstitutionResponse(InstitutionSummaryResponse):
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    created_at: datetime
    updated_at: datetime


InstitutionPage = Page[InstitutionSummaryResponse]


class AuthorInstitutionLinkCreate(InputModel):
    institution_id: UUID
    department: str | None = Field(default=None, max_length=255)
    position_title: str | None = Field(default=None, max_length=255)
    valid_from: date | None = None
    valid_to: date | None = None
    is_current: bool = False
    display_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_dates(self):
        if (
            self.valid_from is not None
            and self.valid_to is not None
            and self.valid_to < self.valid_from
        ):
            raise ValueError("valid_to 不得早于 valid_from")
        return self


class AuthorInstitutionLinkUpdate(InputModel):
    institution_id: UUID | None = None
    department: str | None = Field(default=None, max_length=255)
    position_title: str | None = Field(default=None, max_length=255)
    valid_from: date | None = None
    valid_to: date | None = None
    is_current: bool | None = None
    display_order: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_change(self):
        require_update_fields(self)
        if (
            self.valid_from is not None
            and self.valid_to is not None
            and self.valid_to < self.valid_from
        ):
            raise ValueError("valid_to 不得早于 valid_from")
        return self


class AuthorInstitutionLinkResponse(OutputModel):
    id: UUID
    author_id: UUID
    institution_id: UUID
    institution_name: str = Field(max_length=255)
    department: str | None = Field(default=None, max_length=255)
    position_title: str | None = Field(default=None, max_length=255)
    valid_from: date | None = None
    valid_to: date | None = None
    is_current: bool
    display_order: int = Field(ge=0)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    postal_code: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    created_at: datetime
    updated_at: datetime


AuthorInstitutionResponse = AuthorInstitutionLinkResponse
AuthorInstitutionPage = Page[AuthorInstitutionLinkResponse]


class AuthorizationAuthorOption(OutputModel):
    id: UUID
    display_name: str


class AuthorizationUserOption(OutputModel):
    id: UUID
    username: str
    display_name: str


class AuthorizationOptionsResponse(OutputModel):
    authors: list[AuthorizationAuthorOption]
    users: list[AuthorizationUserOption]


class AuthorizationCreate(InputModel):
    author_id: UUID
    user_id: UUID
    permissions: list[PermissionCode] = Field(min_length=1, max_length=10)
    valid_from: AwareDatetime
    valid_to: AwareDatetime
    evidence_ref: str | None = Field(default=None, max_length=1024)
    notes: str | None = None

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, value: list[PermissionCode]):
        if len(value) != len(set(value)):
            raise ValueError("不允许重复的权限")
        return sorted(value)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.valid_to <= self.valid_from:
            raise ValueError("valid_to 必须晚于 valid_from")
        return self


class AuthorizationUpdate(InputModel):
    permissions: list[PermissionCode] | None = Field(
        default=None, min_length=1, max_length=10
    )
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    evidence_ref: str | None = Field(default=None, max_length=1024)
    notes: str | None = None

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, value: list[PermissionCode] | None):
        if value is None:
            raise ValueError("permissions 不能为空")
        if len(value) != len(set(value)):
            raise ValueError("不允许重复的权限")
        return sorted(value)

    @model_validator(mode="after")
    def validate_change(self):
        require_update_fields(self)
        for field_name in ("valid_from", "valid_to"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为空")
        if (
            self.valid_from is not None
            and self.valid_to is not None
            and self.valid_to <= self.valid_from
        ):
            raise ValueError("valid_to 必须晚于 valid_from")
        return self


class AuthorizationRevokeRequest(InputModel):
    reason: str | None = Field(default=None, max_length=2000)


class AuthorizationResponse(OutputModel):
    id: UUID
    author_id: UUID
    user_id: UUID
    permissions: list[PermissionCode] = Field(min_length=1, max_length=10)
    valid_from: AwareDatetime
    valid_to: AwareDatetime
    evidence_ref: str | None = Field(default=None, max_length=1024)
    notes: str | None = None
    revoked_at: datetime | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    validity_status: Literal[
        "not_yet_active", "active", "expired", "revoked", "inactive_subject"
    ]

    @field_validator("permissions")
    @classmethod
    def normalize_permissions(cls, value: list[PermissionCode]):
        return sorted(set(value))

    @model_validator(mode="after")
    def validate_dates(self):
        if self.valid_to <= self.valid_from:
            raise ValueError("valid_to 必须晚于 valid_from")
        return self


AuthorizationPage = Page[AuthorizationResponse]
