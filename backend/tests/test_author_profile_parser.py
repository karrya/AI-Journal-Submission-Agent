import pytest

from app.services.author_profile_parser import parse_author_profile_text

EMAIL = "@".join(("author", "example.org"))
PASSWORD = "Synthetic-Passphrase-123!"
SAMPLE = "\n".join(
    [
        "韩某",
        "示例大学，体育学院，河南 新郑 451150",
        "San Zhang",
        "Example University, School of Physical Education, Xinzheng, Henan 451150, China.",
        "作者简介：（英文翻译）",
        "韩某（1980.1-），女，硕士，副教授，研究领域为体育教育。",
        "San Zhang (born January 1980), associate professor, researches physical education.",
        f"邮箱信息：{EMAIL}  密码：{PASSWORD}",
    ]
)


def test_parses_one_bilingual_author_without_external_inference():
    result = parse_author_profile_text(SAMPLE)
    draft = result.draft
    assert draft.display_name == "韩某"
    assert draft.affiliation_zh.startswith("示例大学")
    assert draft.english_display_name == "San Zhang"
    assert draft.family_name == "San"
    assert draft.given_name == "Zhang"
    assert draft.affiliation_en.startswith("Example University")
    assert draft.biography_zh.startswith("韩某")
    assert draft.biography_en.startswith("San Zhang")
    assert draft.primary_email == EMAIL
    assert draft.registration_password == PASSWORD
    assert draft.phone_number is None


def test_labels_orcid_and_phone_are_supported():
    result = parse_author_profile_text(
        "中文姓名：李某\n英文姓名：Si Li\n单位：示例学院\n"
        "Affiliation: Example College\nBiography: Example biography.\n"
        "ORCID: 0000-0002-1825-0097\n手机号：+86 13800000000"
    )
    assert result.draft.display_name == "李某"
    assert result.draft.english_display_name == "Si Li"
    assert result.draft.orcid == "0000-0002-1825-0097"
    assert result.draft.phone_country_code == "+86"
    assert result.draft.phone_number == "13800000000"


def test_tab_separated_docx_table_rows_are_supported():
    result = parse_author_profile_text(
        "中文姓名\t李某\n英文姓名\tSi Li\n"
        "中文单位\t示例学院\n英文单位\tExample College"
    )
    assert result.draft.display_name == "李某"
    assert result.draft.english_display_name == "Si Li"
    assert result.draft.affiliation_zh == "示例学院"
    assert result.draft.affiliation_en == "Example College"


def test_secret_never_appears_in_warnings_or_unparsed_summary():
    secret = "Synthetic-Canary-Password-999!"
    result = parse_author_profile_text(f"无法识别内容 密码：{secret}")
    assert secret not in "\n".join(result.warnings)


def test_missing_fields_are_blank_and_warned_without_translation():
    result = parse_author_profile_text("姓名：王某")
    assert result.draft.display_name == "王某"
    assert result.draft.biography_en is None
    assert result.draft.registration_password is None
    assert any("密码" in warning for warning in result.warnings)


def test_email_prefix_is_not_inferred_as_phone():
    email = "@".join(("15600000000", "example.org"))
    result = parse_author_profile_text(f"邮箱：{email}")
    assert result.draft.primary_email == email
    assert result.draft.phone_number is None


@pytest.mark.parametrize(
    ("text", "field", "expected"),
    [
        ("Biography: Researcher. Password: Synthetic-Canary-999!", "biography_en", "Researcher."),
        ("Affiliation: Example University. Password: Synthetic-Canary-999!", "affiliation_en", "Example University."),
        ("单位：示例大学。密码：Synthetic-Canary-999!", "affiliation_zh", "示例大学。"),
    ],
)
def test_same_line_password_never_contaminates_other_fields(text, field, expected):
    secret = "Synthetic-Canary-999!"
    result = parse_author_profile_text(text)
    assert getattr(result.draft, field) == expected
    assert result.draft.registration_password == secret
    for name, value in result.draft.model_dump().items():
        if name != "registration_password":
            assert secret not in str(value), name
