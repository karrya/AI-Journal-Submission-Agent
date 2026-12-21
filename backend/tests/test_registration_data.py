import hashlib
from datetime import timedelta

import pytest

from app.automation.registration_contracts import RegistrationAutomationError
from app.automation.registration_data import RegistrationDataProvider
from app.security.author_passwords import encrypt_author_password
from app.models import (
    Author,
    AuthorAuthorization,
    AuthorEmail,
    AuthorInstitution,
    Institution,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    RegistrationTask,
    User,
    utc_now,
)


class FakeCredentialStore:
    def __init__(self):
        self.values = {}

    def put(self, *, login_name: str, secret: str) -> str:
        self.values[login_name] = secret
        return login_name

    def get(self, reference: str) -> str | None:
        return self.values.get(reference)

    def delete(self, reference: str) -> None:
        self.values.pop(reference, None)


def build_task(db_session):
    user = User(
        username="registration-data-user",
        normalized_username="registration-data-user",
        display_name="Registration Data User",
        password_hash="test-only",
    )
    author = Author(
        given_name="Ada",
        family_name="Lovelace",
        display_name="Ada Lovelace",
        alternate_names=[],
        registration_password_ciphertext=encrypt_author_password(
            "synthetic-author-password"
        ),
    )
    publisher = Publisher(name="Data Publisher", normalized_name="data publisher")
    db_session.add_all([user, author, publisher])
    db_session.flush()
    db_session.add(AuthorEmail(
        author_id=author.id,
        email="synthetic-login",
        normalized_email="synthetic-login",
        purpose="registration",
        is_primary=True,
        verification_status="verified",
        authorization_status="authorized",
    ))
    journal = Journal(
        publisher_id=publisher.id,
        name="Data Journal",
        subject_categories=[],
        article_types=[],
        identity_status="VERIFIED",
    )
    db_session.add(journal)
    db_session.flush()
    portal = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://register.example/start",
        final_url="https://register.example/start",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="PUBLIC_ACCESS",
        platform_code="TEST_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="register.example",
        adapter_code="TEST_ADAPTER",
        adapter_name="Test Adapter",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=["register.example"],
        support_status="SUPPORTED",
    )
    now = utc_now()
    grant = AuthorAuthorization(
        author_id=author.id,
        user_id=user.id,
        permissions=["account:register"],
        valid_from=now - timedelta(days=1),
        valid_to=now + timedelta(days=1),
    )
    db_session.add_all([portal, grant])
    db_session.flush()
    task = RegistrationTask(
        author_id=author.id,
        publisher_id=publisher.id,
        journal_id=journal.id,
        portal_id=portal.id,
        authorization_id=grant.id,
        platform_code="TEST_PLATFORM",
        adapter_code="TEST_ADAPTER",
        adapter_version="1.0.0",
        idempotency_key="registration-data-task-0001",
    )
    db_session.add(task)
    db_session.commit()
    return task


def test_loads_author_data_and_keeps_secret_out_of_checkpoint(db_session):
    task = build_task(db_session)
    store = FakeCredentialStore()
    provider = RegistrationDataProvider(store=store)

    data = provider.load(task, db_session)
    retried = provider.load(task, db_session)

    assert data.login_name == "synthetic-login"
    assert data.profile["given_name"] == "Ada"
    assert data.profile["family_name"] == "Lovelace"
    assert data.portal_url == "https://register.example/start"
    assert data.allowed_hosts == ("register.example",)
    assert data.adapter_code == "TEST_ADAPTER"
    assert data.adapter_version == "1.0.0"
    assert data.secret == "synthetic-author-password"
    assert retried.secret == data.secret
    assert store.values == {}
    assert "secret" not in data.checkpoint
    assert "password" not in data.checkpoint


def test_loads_academic_profile_fields_for_registration_salutation(db_session):
    task = build_task(db_session)
    author = db_session.get(Author, task.author_id)
    author.professional_title_en = "Associate Professor"
    author.professional_title_zh = "副教授"
    author.degree_en = "Master's degree"
    author.gender = "female"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(
        task, db_session
    )

    author.salutation = "Prof."
    author.department_zh = "体育学院"
    author.department_en = "School of Physical Education"
    author.address_line1 = "示例路 1 号"
    author.address_line2 = "Building B"
    author.city = "郑州"
    author.region = "河南"
    author.postal_code = "450000"
    author.country_code = "CN"
    author.affiliation_en = "Example University"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(
        task, db_session
    )

    assert data.profile["professional_title_en"] == "Associate Professor"
    assert data.profile["professional_title_zh"] == "副教授"
    assert data.profile["degree_en"] == "Master's degree"
    assert data.profile["gender"] == "female"
    assert data.profile["title"] == "Associate Professor"
    assert data.profile["salutation"] == "Prof."
    assert data.profile["department"] == "School of Physical Education"
    assert data.profile["position_title"] == "Associate Professor"
    assert data.profile["address_line1"] == "示例路 1 号"
    assert data.profile["address_line2"] == "Building B"
    assert data.profile["city"] == "郑州"
    assert data.profile["region"] == "河南"
    assert data.profile["postal_code"] == "450000"
    assert data.profile["country_code"] == "CN"


def test_missing_all_passwords_is_rejected_without_generating_secret(db_session):
    task = build_task(db_session)
    author = db_session.get(Author, task.author_id)
    author.registration_password_ciphertext = None
    db_session.commit()
    store = FakeCredentialStore()
    with pytest.raises(RegistrationAutomationError) as error:
        RegistrationDataProvider(store=store).load(task, db_session)
    assert error.value.code == "REGISTRATION_DATA_INCOMPLETE"
    assert store.values == {}


def test_new_affiliation_does_not_mix_legacy_structured_address(db_session):
    task = build_task(db_session)
    author = db_session.get(Author, task.author_id)
    author.affiliation_en = "New English affiliation"
    institution = Institution(
        name="Legacy Institution",
        normalized_name="legacy institution",
        city="Legacy City",
        postal_code="000000",
        country_code="CN",
    )
    db_session.add(institution)
    db_session.flush()
    db_session.add(
        AuthorInstitution(
            author_id=author.id,
            institution_id=institution.id,
            department="Legacy Department",
            position_title="Legacy Title",
            is_current=True,
        )
    )
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(
        task, db_session
    )
    assert data.profile["institution_name"] == "New English affiliation"
    for field in ("department", "position_title", "city", "postal_code", "country_code"):
        assert data.profile[field] == ""

    author.affiliation_en = None
    db_session.commit()
    legacy = RegistrationDataProvider(store=FakeCredentialStore()).load(
        task, db_session
    )
    assert legacy.profile["institution_name"] == "Legacy Institution"
    assert legacy.profile["department"] == "Legacy Department"
    assert legacy.profile["position_title"] == "Legacy Title"
    assert legacy.profile["city"] == "Legacy City"
    assert legacy.profile["postal_code"] == "000000"
    assert legacy.profile["country_code"] == "CN"


def test_loads_publisher_registration_code(db_session):
    task = build_task(db_session)
    publisher = db_session.get(Publisher, task.publisher_id)
    publisher.registration_code = "ELSEVIER"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.publisher_code == "ELSEVIER"


def test_rejects_tampered_email_snapshot_hash(db_session):
    task = build_task(db_session)
    email = db_session.query(AuthorEmail).filter_by(author_id=task.author_id).one()
    user = db_session.query(User).filter_by(username="registration-data-user").one()
    task.registration_email_id = email.id
    task.registration_email_snapshot = "tampered@example.com"
    task.registration_email_hash = hashlib.sha256(
        b"synthetic-login"
    ).hexdigest()
    task.registration_email_confirmed_by = user.id
    task.registration_email_confirmed_at = utc_now()
    db_session.commit()
    store = FakeCredentialStore()

    with pytest.raises(RegistrationAutomationError) as error:
        RegistrationDataProvider(store=store).load(task, db_session)

    assert error.value.code == "REGISTRATION_DATA_INCOMPLETE"
    assert store.values == {}


def test_legacy_task_still_requires_verified_authorized_email(db_session):
    task = build_task(db_session)
    task.registration_email_id = None
    db_session.query(AuthorEmail).delete()
    db_session.commit()
    store = FakeCredentialStore()
    provider = RegistrationDataProvider(store=store)

    with pytest.raises(RegistrationAutomationError) as error:
        provider.load(task, db_session)

    assert error.value.code == "REGISTRATION_DATA_INCOMPLETE"
    assert store.values == {}


def test_adapter_portal_exposes_email_trust_without_browser_trust(db_session):
    task = build_task(db_session)
    portal = db_session.get(JournalSubmissionPortal, task.portal_id)
    portal.automation_mode = "ADAPTER"
    portal.trust_domain_set = ["register.example"]
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.trust_domains == ()
    assert data.email_trust_domains == ("register.example",)


def test_uses_author_registration_password_when_set(db_session):
    from app.models import Author
    from app.security.author_passwords import encrypt_author_password

    task = build_task(db_session)
    author = db_session.get(Author, task.author_id)
    author.registration_password_ciphertext = encrypt_author_password(
        "author-chosen-password"
    )
    db_session.commit()
    store = FakeCredentialStore()

    data = RegistrationDataProvider(store=store).load(task, db_session)

    assert data.secret == "author-chosen-password"
    assert f"registration:{task.id}" not in store.values


def test_loads_automation_checkpoint_with_projections(db_session):
    task = build_task(db_session)
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
        "email_verified": True,
        "processed_message_hashes": ["hash-1"],
    }
    task.current_step = "SUBMITTED_PENDING_RESULT"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.checkpoint["phase"] == "SUBMITTED"
    assert data.checkpoint["email_verified"] is True
    assert data.checkpoint["current_step"] == "SUBMITTED_PENDING_RESULT"
    assert data.checkpoint["last_external_action"] == "SUBMITTING"
    assert data.checkpoint["browser_handoff_id"] == "handoff-1"
    assert "classified" not in str(data.checkpoint)
