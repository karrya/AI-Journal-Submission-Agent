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


COMPLETE_SAMPLE = "\n".join(
    [
        "期刊：EI源刊JA检索",
        "选题：运动员体能数据监测",
        "韩某",
        "示例大学，体育学院，河南 新郑 451150",
        "San Zhang",
        "Example University, School of Physical Education, Xinzheng, Henan 451150, China.",
        "作者简介：（英文翻译）",
        "韩某（1978.4-），女，汉，河南新乡人，硕士，副教授，主要研究领域为武术与民族传统体育、体育养生，运动与情绪疏导。",
        "San Zhang (born April 1978), female, Han ethnicity, native of Xinxiang, Henan Province. "
        "She holds a master's degree and is an associate professor. "
        "Her main research areas include Wushu and traditional ethnic sports, health preservation; Exercise and Emotional Regulation.",
        f"邮箱信息：{EMAIL}  密码：{PASSWORD}",
    ]
)


def test_manuscript_headers_do_not_hide_complete_author_profile():
    result = parse_author_profile_text(COMPLETE_SAMPLE)
    draft = result.draft
    assert draft.display_name == "韩某"
    assert draft.affiliation_zh.startswith("示例大学")
    assert draft.english_display_name == "San Zhang"
    assert draft.affiliation_en.startswith("Example University")
    assert draft.birth_date == "1978-04"
    assert draft.gender == "female"
    assert draft.ethnicity_zh == "汉"
    assert draft.ethnicity_en == "Han"
    assert draft.native_place_zh == "河南新乡"
    assert draft.native_place_en == "Xinxiang, Henan Province"
    assert draft.degree_zh == "硕士"
    assert draft.degree_en == "master's degree"
    assert draft.professional_title_zh == "副教授"
    assert draft.professional_title_en == "associate professor"
    assert draft.research_areas_zh == [
        "武术与民族传统体育",
        "体育养生",
        "运动与情绪疏导",
    ]
    assert draft.research_areas_en == [
        "Wushu and traditional ethnic sports",
        "health preservation",
        "Exercise and Emotional Regulation",
    ]
    assert not any("6 行内容未识别" in warning for warning in result.warnings)


def test_prefix_and_registration_contact_labels_are_parsed():
    result = parse_author_profile_text(
        "中文姓名：王某\n称谓：Dr.\n院系：体育学院\n"
        "Department: School of Sport\n"
        "地址：示例路 1 号\nAddress line 2: Building B\n"
        "城市：郑州\n省份：河南\n邮编：450000\n国家：中国\n"
        "手机号：+1 555 0100"
    )
    draft = result.draft
    assert draft.salutation == "Dr."
    assert draft.department_zh == "体育学院"
    assert draft.department_en == "School of Sport"
    assert draft.address_line1 == "示例路 1 号"
    assert draft.address_line2 == "Building B"
    assert draft.city == "郑州"
    assert draft.region == "河南"
    assert draft.postal_code == "450000"
    assert draft.country_code == "CN"
    assert draft.phone_country_code == "+1"
    assert draft.phone_number == "5550100"


def test_affiliation_extracts_department_and_postal_region_city():
    result = parse_author_profile_text(COMPLETE_SAMPLE)
    draft = result.draft
    assert draft.salutation == "Prof."
    assert draft.department_zh == "体育学院"
    assert draft.department_en == "School of Physical Education"
    assert draft.city == "Xinzheng"
    assert draft.region == "Henan"
    assert draft.postal_code == "451150"
    assert draft.country_code == "CN"


def test_unknown_salutation_and_country_warn_without_value():
    result = parse_author_profile_text(
        "姓名：王某\n称谓：Captain\n国家：Atlantis"
    )
    assert result.draft.salutation is None
    assert result.draft.country_code is None
    assert "salutation" in result.warning_fields
    assert "country_code" in result.warning_fields


def test_explicit_english_name_parts_take_precedence_over_display_order():
    result = parse_author_profile_text(
        "中文姓名：李某\n英文署名：Zhang San Alex\n"
        "Family name: Zhang\nGiven name: San\nMiddle name: Alex"
    )
    assert result.draft.english_display_name == "Zhang San Alex"
    assert result.draft.family_name == "Zhang"
    assert result.draft.given_name == "San"
    assert result.draft.middle_name == "Alex"
    assert not any("请确认英文姓和英文名" in warning for warning in result.warnings)


def test_unlabeled_english_name_parts_are_candidates_requiring_confirmation():
    result = parse_author_profile_text("韩某\nSan Alex Zhang")
    assert result.draft.family_name == "San"
    assert result.draft.given_name == "Alex Zhang"
    assert any("请确认英文姓和英文名" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("姓名：王某\n性别：男", "male"),
        ("姓名：王某\nGender: Female", "female"),
        ("姓名：王某\nSex: Male", "male"),
        ("姓名：王某\nGender: Other", "other"),
    ],
)
def test_explicit_gender_labels_are_normalized(text, expected):
    assert parse_author_profile_text(text).draft.gender == expected


@pytest.mark.parametrize(
    "text",
    [
        "姓名：王女士",
        "作者简介：王先生从事体育研究。",
        "Biography: Research on female athletes and women's health.",
    ],
)
def test_names_titles_and_research_topics_do_not_infer_gender(text):
    assert parse_author_profile_text(text).draft.gender is None


def test_conflicting_bilingual_gender_and_birth_date_are_left_blank():
    result = parse_author_profile_text(
        "王某\nSan Zhang\n作者简介：（英文翻译）\n"
        "王某（1978.4-），女，硕士。\n"
        "San Zhang (born May 1979), male, holds a master's degree."
    )
    assert result.draft.gender is None
    assert result.draft.birth_date is None
    assert any("性别冲突" in warning for warning in result.warnings)
    assert any("出生日期冲突" in warning for warning in result.warnings)


def test_explicit_extended_profile_labels_are_supported():
    result = parse_author_profile_text(
        "姓名：王某\n出生年月：1978年4月\n民族：汉\n籍贯：河南新乡\n"
        "学位：硕士\n职称：副教授\n研究方向：体育教育、体育养生"
    )
    assert result.draft.birth_date == "1978-04"
    assert result.draft.ethnicity_zh == "汉"
    assert result.draft.native_place_zh == "河南新乡"
    assert result.draft.degree_zh == "硕士"
    assert result.draft.professional_title_zh == "副教授"
    assert result.draft.research_areas_zh == ["体育教育", "体育养生"]


def test_unrecognized_gender_is_blank_with_warning():
    result = parse_author_profile_text("姓名：王某\nGender: undisclosed")
    assert result.draft.gender is None
    assert any("性别" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    "text",
    [
        "中文简介：王某，教授，从事体育研究。",
        "Biography: Research on female athletes and women's health.",
    ],
)
def test_biography_without_research_statement_does_not_invent_research_areas(text):
    result = parse_author_profile_text(text)
    assert result.draft.research_areas_zh is None
    assert result.draft.research_areas_en is None


def test_long_biography_without_research_statement_returns_preview_not_error():
    result = parse_author_profile_text("Biography: " + "Research narrative. " * 30)
    assert result.draft.biography_en is not None
    assert result.draft.research_areas_en is None


def test_multiline_labeled_research_areas_are_separate_items():
    result = parse_author_profile_text("姓名：王某\n研究方向：\n体育教育\n运动心理")
    assert result.draft.research_areas_zh == ["体育教育", "运动心理"]


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("姓名：王某\n中文简介：王某，教授，指导硕士研究生。", "degree_zh"),
        ("姓名：王某\n中文简介：王某，师从李明教授，从事体育研究。", "professional_title_zh"),
        ("姓名：Wei Wang\nBiography: Wei Wang studies female ethnicity in sport.", "ethnicity_en"),
    ],
)
def test_non_self_biography_content_is_not_attributed_to_author(text, field):
    result = parse_author_profile_text(text)
    assert getattr(result.draft, field) is None


def test_explicit_name_parts_conflicting_with_full_name_warn_without_overwrite():
    result = parse_author_profile_text(
        "姓名：李某\n英文署名：San Alex Zhang\n"
        "Family name: Zhang\nGiven name: San\nMiddle name: Alex"
    )
    assert result.draft.family_name == "Zhang"
    assert result.draft.given_name == "San"
    assert any("全名顺序不一致" in warning for warning in result.warnings)


def test_warning_fields_identify_controls_requiring_human_review():
    result = parse_author_profile_text(COMPLETE_SAMPLE)
    assert set(result.warning_fields) == {
        "english_display_name",
        "family_name",
        "given_name",
        "phone_number",
        "address_line1",
    }

    conflict = parse_author_profile_text(
        "王某\nSan Zhang\n作者简介：（英文翻译）\n"
        "王某（1978.4-），女，硕士。\n"
        "San Zhang (born May 1979), male, holds a master's degree."
    )
    assert {"gender", "birth_date"} <= set(conflict.warning_fields)

    missing = parse_author_profile_text("姓名：王某")
    assert {
        "english_display_name",
        "family_name",
        "given_name",
        "primary_email",
        "registration_password",
    } <= set(missing.warning_fields)
