import pytest
from sqlalchemy import func, select, text

from app.models import Author, AuthorEmail, OperationLog, utc_now
from test_authors_api import active_grant

EMAIL = "@".join(("author", "example.org"))
CHANGED_EMAIL = "@".join(("changed", "example.org"))
PASSWORD = "Synthetic-Passphrase-123!"
NEW_PASSWORD = "Synthetic-New-Passphrase-456!"


def profile_payload(**overrides):
    payload = {
        "display_name": "韩某",
        "english_display_name": "San Zhang",
        "given_name": "Zhang",
        "middle_name": None,
        "family_name": "San",
        "orcid": None,
        "phone_country_code": None,
        "phone_number": None,
        "affiliation_zh": "示例大学，体育学院",
        "affiliation_en": "Example University, School of Physical Education",
        "biography_zh": "中文简介",
        "biography_en": "English biography",
        "birth_date": "1978-04",
        "gender": "female",
        "ethnicity_zh": "汉",
        "ethnicity_en": "Han",
        "native_place_zh": "河南新乡",
        "native_place_en": "Xinxiang, Henan",
        "degree_zh": "硕士",
        "degree_en": "Master's degree",
        "professional_title_zh": "副教授",
        "professional_title_en": "Associate Professor",
        "salutation": "Prof.",
        "department_zh": "体育学院",
        "department_en": "School of Physical Education",
        "address_line1": "示例路 1 号",
        "address_line2": "Building B",
        "city": "郑州",
        "region": "河南",
        "postal_code": "450000",
        "country_code": "CN",
        "research_areas_zh": ["体育教育", "体育养生"],
        "research_areas_en": ["Physical education", "Health preservation"],
        "notes": "内部备注",
        "status": "active",
        "primary_email": EMAIL,
        "email_authorized": True,
        "registration_password": PASSWORD,
        "confirm_identity_change": True,
        "confirm_email_binding": True,
    }
    payload.update(overrides)
    return payload


def create_profile(client, **overrides):
    response = client.post("/api/v1/author-profiles", json=profile_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def test_create_profile_is_atomic_and_password_is_write_only(
    client, admin_context, db_session
):
    body = create_profile(client)
    assert body["display_name"] == "韩某"
    assert body["english_display_name"] == "San Zhang"
    assert body["primary_email"] == EMAIL
    assert body["email_authorization_status"] == "authorized"
    assert body["email_verification_status"] == "unverified"
    assert body["registration_password_set"] is True
    assert "registration_password" not in body
    author = db_session.get(Author, body["id"])
    assert author.registration_password_ciphertext != PASSWORD
    assert PASSWORD not in str(body)
    for log in db_session.scalars(select(OperationLog)).all():
        audit_text = str(log.before_summary) + str(log.after_summary)
        assert PASSWORD not in audit_text
        assert EMAIL not in audit_text
        assert "示例大学" not in audit_text
        assert "中文简介" not in audit_text


def test_extended_profile_fields_round_trip(client, admin_context):
    body = create_profile(client)
    assert body["birth_date"] == "1978-04"
    assert body["gender"] == "female"
    assert body["ethnicity_zh"] == "汉"
    assert body["native_place_en"] == "Xinxiang, Henan"
    assert body["degree_zh"] == "硕士"
    assert body["professional_title_en"] == "Associate Professor"
    assert body["salutation"] == "Prof."
    assert body["department_en"] == "School of Physical Education"
    assert body["address_line1"] == "示例路 1 号"
    assert body["city"] == "郑州"
    assert body["region"] == "河南"
    assert body["postal_code"] == "450000"
    assert body["country_code"] == "CN"
    assert body["research_areas_zh"] == ["体育教育", "体育养生"]

    loaded = client.get(f"/api/v1/author-profiles/{body['id']}")
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["research_areas_en"] == [
        "Physical education",
        "Health preservation",
    ]


def test_extended_profile_text_is_normalized_and_blank_becomes_null(
    client, admin_context
):
    body = create_profile(client, native_place_en="  Café  ", ethnicity_zh="   ")
    assert body["native_place_en"] == "Café"
    assert body.get("ethnicity_zh") is None


def test_legacy_aggregate_update_preserves_omitted_extended_fields(
    client, admin_context, db_session
):
    created = create_profile(client)
    legacy_payload = profile_payload(registration_password=None)
    for field in (
        "birth_date",
        "gender",
        "ethnicity_zh",
        "ethnicity_en",
        "native_place_zh",
        "native_place_en",
        "degree_zh",
        "degree_en",
        "professional_title_zh",
        "professional_title_en",
        "research_areas_zh",
        "research_areas_en",
    ):
        legacy_payload.pop(field)
    response = client.put(
        f"/api/v1/author-profiles/{created['id']}", json=legacy_payload
    )
    assert response.status_code == 200, response.text
    assert response.json()["gender"] == "female"
    assert response.json()["birth_date"] == "1978-04"
    assert response.json()["research_areas_zh"] == ["体育教育", "体育养生"]
    db_session.expire_all()
    author = db_session.get(Author, created["id"])
    assert author.ethnicity_zh == "汉"
    assert author.professional_title_en == "Associate Professor"


def test_extended_profile_audit_contains_only_normalized_gender(
    client, admin_context, db_session
):
    body = create_profile(client)
    log = db_session.scalar(
        select(OperationLog).where(
            OperationLog.action == "author.profile.create",
            OperationLog.target_id == body["id"],
        )
    )
    serialized = str(log.before_summary) + str(log.after_summary)
    assert "female" in serialized
    for private_value in (
        "1978-04",
        "河南新乡",
        "Xinxiang, Henan",
        "Master's degree",
        "Associate Professor",
        "体育教育",
        "Health preservation",
        "中文简介",
        "English biography",
    ):
        assert private_value not in serialized


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("gender", "unknown"),
        ("birth_date", "1978-13"),
        ("birth_date", "1978-02-30"),
        ("research_areas_zh", ["体育教育", 123]),
        ("research_areas_en", ["   "]),
        ("country_code", "CHN"),
        ("salutation", "Captain"),
    ],
)
def test_extended_profile_rejects_invalid_values(
    client, admin_context, field, value
):
    response = client.post(
        "/api/v1/author-profiles", json=profile_payload(**{field: value})
    )
    assert response.status_code == 422


def test_create_profile_requires_password(client, admin_context):
    payload = profile_payload()
    del payload["registration_password"]
    response = client.post("/api/v1/author-profiles", json=payload)
    assert response.status_code == 422


def test_legacy_profile_requires_password_without_modifying_author(
    client, admin_context, author, db_session
):
    response = client.get(f"/api/v1/author-profiles/{author.id}")
    assert response.status_code == 200, response.text
    assert response.json().get("primary_email") is None
    assert response.json()["registration_password_set"] is False

    original_name = author.display_name
    updated = client.put(
        f"/api/v1/author-profiles/{author.id}",
        json=profile_payload(display_name="不应保存", registration_password=None),
    )
    assert updated.status_code == 422
    assert updated.json()["code"] == "REGISTRATION_PASSWORD_REQUIRED"
    db_session.expire_all()
    assert db_session.get(Author, author.id).display_name == original_name


def test_update_keeps_or_replaces_password_without_returning_it(
    client, admin_context, db_session
):
    created = create_profile(client)
    author = db_session.get(Author, created["id"])
    original_ciphertext = author.registration_password_ciphertext
    payload = profile_payload(display_name="韩某更新")
    del payload["registration_password"]
    kept = client.put(f"/api/v1/author-profiles/{created['id']}", json=payload)
    assert kept.status_code == 200, kept.text
    db_session.rollback()
    assert db_session.get(Author, created["id"]).registration_password_ciphertext == (
        original_ciphertext
    )

    replaced = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(registration_password=NEW_PASSWORD),
    )
    assert replaced.status_code == 200, replaced.text
    assert NEW_PASSWORD not in replaced.text
    db_session.rollback()
    replaced_ciphertext = db_session.scalar(
        select(Author.registration_password_ciphertext).where(
            Author.id == created["id"]
        )
    )
    assert replaced_ciphertext != original_ciphertext


def test_update_preserves_verification_for_same_email_and_resets_changed_email(
    client, admin_context, db_session
):
    created = create_profile(client)
    email = db_session.scalar(
        select(AuthorEmail).where(AuthorEmail.author_id == created["id"])
    )
    email.verification_status = "verified"
    email.authorization_status = "authorized"
    db_session.commit()

    same = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(email_authorized=False, registration_password=None),
    )
    assert same.status_code == 200, same.text
    assert same.json()["email_verification_status"] == "verified"
    assert same.json()["email_authorization_status"] == "unconfirmed"

    changed = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(primary_email=CHANGED_EMAIL, registration_password=None),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["primary_email"] == CHANGED_EMAIL
    assert changed.json()["email_verification_status"] == "unverified"
    assert changed.json()["email_authorization_status"] == "authorized"


def test_password_encryption_failure_rolls_back_author_and_email(
    client, admin_context, db_session, monkeypatch
):
    before_authors = db_session.scalar(select(func.count(Author.id)))
    before_emails = db_session.scalar(select(func.count(AuthorEmail.id)))

    def fail_encryption(password):
        raise RuntimeError("synthetic encryption failure")

    monkeypatch.setattr(
        "app.services.author_profiles.encrypt_author_password", fail_encryption
    )
    with pytest.raises(RuntimeError, match="synthetic encryption failure"):
        client.post("/api/v1/author-profiles", json=profile_payload())
    db_session.expire_all()
    assert db_session.scalar(select(func.count(Author.id))) == before_authors
    assert db_session.scalar(select(func.count(AuthorEmail.id))) == before_emails


def test_reusing_soft_deleted_email_rolls_back_profile(
    client, admin_context, db_session
):
    created = create_profile(client)
    email = db_session.scalar(
        select(AuthorEmail).where(AuthorEmail.author_id == created["id"])
    )
    email.deleted_at = utc_now()
    db_session.commit()
    response = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(display_name="不应保存", registration_password=None),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "AUTHOR_PROFILE_CONFLICT"
    db_session.expire_all()
    assert db_session.get(Author, created["id"]).display_name == "韩某"


def test_aggregate_profile_requires_email_permission_and_admin_create(
    client, operator_context, author, grant_factory
):
    active_grant(
        grant_factory,
        user=operator_context.user,
        author=author,
        permissions=["author:profile:read", "author:profile:update"],
    )
    denied_get = client.get(f"/api/v1/author-profiles/{author.id}")
    assert denied_get.status_code == 403
    denied_put = client.put(
        f"/api/v1/author-profiles/{author.id}", json=profile_payload()
    )
    assert denied_put.status_code == 403
    denied_create = client.post("/api/v1/author-profiles", json=profile_payload())
    assert denied_create.status_code == 403


def test_aggregate_profile_requires_csrf(client, admin_context):
    client.headers["X-CSRF-Token"] = "wrong"
    response = client.post("/api/v1/author-profiles", json=profile_payload())
    assert response.status_code == 403


def test_english_display_update_preserves_other_alternate_names(
    client, admin_context, db_session
):
    created = create_profile(client)
    author = db_session.get(Author, created["id"])
    author.alternate_names = [
        {"language": "en", "display_name": "Old Name"},
        {"language": "fr", "display_name": "Nom"},
        {"language": "en", "display_name": "Second English"},
    ]
    db_session.commit()
    response = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(english_display_name="New English", registration_password=None),
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    names = db_session.get(Author, created["id"]).alternate_names
    assert {"language": "fr", "display_name": "Nom"} in names
    assert {"language": "en", "display_name": "Second English"} in names
    assert {"language": "en", "display_name": "Old Name"} not in names
    assert response.json()["english_display_name"] == "New English"


def test_update_without_phone_read_preserves_hidden_phone(
    client, admin_context, operator, auth_context_factory, grant_factory, db_session, db_engine
):
    created = create_profile(
        client, phone_country_code="+86", phone_number="13800000000"
    )
    author = db_session.get(Author, created["id"])
    assert author.phone_country_code == "+86"
    assert author.phone_number == "13800000000"
    auth_context_factory(operator)
    active_grant(
        grant_factory,
        user=operator,
        author=author,
        permissions=[
            "author:profile:read",
            "author:profile:update",
            "author:email:read",
        ],
    )
    response = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(
            display_name="保留隐藏电话",
            phone_country_code=None,
            phone_number=None,
            registration_password=None,
        ),
    )
    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == "保留隐藏电话"
    with db_engine.connect() as connection:
        phone = connection.execute(
            text(
                "SELECT phone_country_code, phone_number FROM authors WHERE id = :id"
            ),
            {"id": created["id"]},
        ).one()
    assert phone.phone_country_code == "+86"
    assert phone.phone_number == "13800000000"
