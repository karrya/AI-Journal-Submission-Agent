"""Admission checks limit registration to verified, supported V0.1 targets."""

from uuid import uuid4

import pytest

from app.core.errors import AppError
from app.models import Journal, JournalSubmissionPortal, Publisher, utc_now
from app.services.registration_admission import (
    require_generic_registration_target,
    require_supported_registration_target,
)


@pytest.fixture
def publisher(db_session):
    record = Publisher(name="Elsevier", normalized_name="elsevier")
    db_session.add(record)
    db_session.flush()
    return record


@pytest.fixture
def support(db_session, publisher):
    publisher.registration_code = "ELSEVIER"
    publisher.registration_support_status = "SUPPORTED"
    publisher.registration_support_level = "V0_1"
    publisher.registration_official_domains = ["example.com"]
    db_session.flush()
    return publisher


@pytest.fixture
def journal(db_session, publisher):
    record = Journal(
        publisher_id=publisher.id,
        name="Admission Journal",
        subject_categories=[],
        article_types=[],
        identity_status="VERIFIED",
    )
    db_session.add(record)
    db_session.flush()
    return record


@pytest.fixture
def other_journal(db_session):
    other_publisher = Publisher(
        name="Other Publisher", normalized_name="other publisher"
    )
    db_session.add(other_publisher)
    db_session.flush()
    record = Journal(
        publisher_id=other_publisher.id,
        name="Other Journal",
        subject_categories=[],
        article_types=[],
    )
    db_session.add(record)
    db_session.flush()
    return record


@pytest.fixture
def portal(db_session, journal, support):
    record = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://example.com/register",
        final_url="https://example.com/register",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="TEST_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="example.com",
        adapter_code="TEST_ADAPTER",
        adapter_name="Test Adapter",
        adapter_version="1.0.0",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=["example.com"],
        adapter_last_verified_at=utc_now(),
        support_status="SUPPORTED",
    )
    db_session.add(record)
    db_session.commit()
    return record


def assert_admission_error(
    db_session,
    publisher_id,
    journal_id,
    portal_id,
    platform_code,
    expected_status,
    expected_code,
):
    with pytest.raises(AppError) as caught:
        require_supported_registration_target(
            db_session, publisher_id, journal_id, portal_id, platform_code
        )
    assert caught.value.status_code == expected_status
    assert caught.value.code == expected_code


def test_supported_target_returns_bound_records(db_session, publisher, journal, portal):
    result = require_supported_registration_target(
        db_session, publisher.id, journal.id, portal.id, portal.platform_code
    )

    assert result.publisher is publisher
    assert result.journal is journal
    assert result.portal is portal
    assert result.portal.adapter_code == "TEST_ADAPTER"


@pytest.mark.parametrize(
    ("field", "value"),
    [("registration_support_status", "DISABLED"), ("registration_support_level", "V0_2")],
)
def test_publisher_support_status_no_longer_restricts_verified_journal(
    db_session, publisher, journal, portal, support, field, value
):
    setattr(support, field, value)
    db_session.commit()

    result = require_supported_registration_target(
        db_session, publisher.id, journal.id, portal.id, portal.platform_code
    )
    assert result.journal is journal


def test_sixth_publisher_with_verified_journal_is_accepted(db_session, journal, portal):
    publisher = db_session.get(Publisher, journal.publisher_id)
    publisher.name = "Sixth Publisher"
    publisher.normalized_name = "sixth publisher"
    publisher.registration_code = "MDPI"
    db_session.commit()

    result = require_supported_registration_target(
        db_session, publisher.id, journal.id, portal.id, portal.platform_code
    )
    assert result.publisher is publisher


def test_unverified_journal_identity_is_rejected(db_session, publisher, journal, portal):
    journal.identity_status = "UNVERIFIED"
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        409,
        "JOURNAL_IDENTITY_NOT_VERIFIED",
    )


@pytest.mark.parametrize("journal_id", [None, "deleted"])
def test_missing_or_deleted_journal_is_not_found(
    db_session, publisher, journal, portal, journal_id
):
    if journal_id == "deleted":
        journal.deleted_at = utc_now()
        db_session.commit()
        journal_id = journal.id
    else:
        journal_id = str(uuid4())

    assert_admission_error(
        db_session,
        publisher.id,
        journal_id,
        portal.id,
        portal.platform_code,
        404,
        "RESOURCE_NOT_FOUND",
    )


def test_publisher_journal_mismatch_is_rejected(
    db_session, publisher, other_journal, portal
):
    assert_admission_error(
        db_session,
        publisher.id,
        other_journal.id,
        portal.id,
        portal.platform_code,
        409,
        "JOURNAL_PUBLISHER_MISMATCH",
    )


def test_portal_from_another_journal_is_not_found(
    db_session, publisher, journal, portal, other_journal
):
    portal.journal_id = other_journal.id
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        404,
        "JOURNAL_ENDPOINT_NOT_FOUND",
    )


def test_unsupported_portal_is_rejected(db_session, publisher, journal, portal):
    portal.support_status = "TESTING"
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        409,
        "JOURNAL_ENDPOINT_NOT_SUPPORTED",
    )


def test_unverified_portal_is_rejected(db_session, publisher, journal, portal):
    portal.verification_status = "NEEDS_REVIEW"
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        409,
        "JOURNAL_ENDPOINT_NOT_VERIFIED",
    )


def test_disabled_adapter_version_is_rejected(db_session, publisher, journal, portal):
    portal.adapter_support_status = "DISABLED"
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        409,
        "PLATFORM_ADAPTER_NOT_SUPPORTED",
    )


def test_platform_code_must_match_portal(db_session, publisher, journal, portal):
    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        "OTHER_PLATFORM",
        409,
        "PLATFORM_ADAPTER_NOT_SUPPORTED",
    )


@pytest.mark.parametrize(
    "final_url",
    [
        "https://example.com.evil.test/register",
        "https://sub.example.com/register",
        "not-a-valid-absolute-url",
    ],
)
def test_non_exact_or_missing_hostname_is_rejected(
    db_session, publisher, journal, portal, final_url
):
    portal.final_url = final_url
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        403,
        "PLATFORM_DOMAIN_NOT_ALLOWED",
    )


def test_hostname_matching_normalizes_case_and_trailing_dot(
    db_session, publisher, journal, portal
):
    portal.final_url = "https://Example.COM./register"
    db_session.commit()

    result = require_supported_registration_target(
        db_session, publisher.id, journal.id, portal.id, portal.platform_code
    )

    assert result.portal is portal


@pytest.mark.parametrize(
    "final_url",
    [
        "http://example.com/register",
        "https://example.com:8443/register",
        "https://example.com:80/register",
    ],
)
def test_registration_requires_https_on_the_standard_tls_port(
    db_session, publisher, journal, portal, final_url
):
    portal.final_url = final_url
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        403,
        "PLATFORM_DOMAIN_NOT_ALLOWED",
    )


def test_normalized_host_must_match_final_url_host(
    db_session, publisher, journal, portal
):
    portal.normalized_host = "other.example.com"
    db_session.commit()

    assert_admission_error(
        db_session,
        publisher.id,
        journal.id,
        portal.id,
        portal.platform_code,
        403,
        "PLATFORM_DOMAIN_NOT_ALLOWED",
    )


@pytest.fixture
def generic_portal(db_session, journal):
    record = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://register.example.com/start",
        final_url="https://register.example.com/start",
        redirect_chain=[],
        verification_status="UNVERIFIED",
        access_status="USER_PROVIDED",
        platform_code="UNKNOWN",
        confidence=0.0,
        evidence_summary=[],
        normalized_host="register.example.com",
        adapter_allowed_domains=[],
        support_status="TESTING",
        entry_source="USER_PROVIDED",
        automation_mode="GENERIC_AI",
        trust_domain_set=["example.com", "register.example.com"],
        trust_basis="USER_PROVIDED",
    )
    db_session.add(record)
    db_session.commit()
    return record


def test_generic_target_accepts_non_whitelist_publisher(
    db_session, publisher, journal, generic_portal
):
    result = require_generic_registration_target(
        db_session, publisher.id, journal.id, generic_portal.id
    )
    assert result.publisher is publisher
    assert result.journal is journal
    assert result.portal is generic_portal


def test_generic_target_rejects_manual_only_portal(
    db_session, publisher, journal, generic_portal
):
    generic_portal.automation_mode = "MANUAL_ONLY"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "GENERIC_AUTOMATION_NOT_ALLOWED"


def test_generic_target_rejects_empty_trust_domains(
    db_session, publisher, journal, generic_portal
):
    generic_portal.trust_domain_set = []
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_generic_target_rejects_host_outside_trust_domains(
    db_session, publisher, journal, generic_portal
):
    generic_portal.final_url = "https://outside.example.net/start"
    generic_portal.normalized_host = "outside.example.net"
    db_session.commit()
    with pytest.raises(AppError) as caught:
        require_generic_registration_target(
            db_session, publisher.id, journal.id, generic_portal.id
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"
