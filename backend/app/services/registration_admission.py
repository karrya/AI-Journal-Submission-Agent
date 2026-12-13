"""Validate supported or explicitly manual registration targets."""

from dataclasses import dataclass
import os
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.automation.trust_domains import host_allowed
from app.core.errors import AppError
from app.models import Journal, JournalSubmissionPortal, Publisher
from app.repositories.registration import RegistrationRepository

V01_PUBLISHER_CODES = frozenset(
    {"SPRINGER_NATURE", "ELSEVIER", "WILEY", "TAYLOR_FRANCIS", "SAGE"}
)


@dataclass(frozen=True)
class AdmissionResult:
    publisher: Publisher
    journal: Journal
    portal: JournalSubmissionPortal


def _require_publisher_and_journal(
    db: Session, publisher_id: str, journal_id: str
) -> tuple[Publisher, Journal]:
    publisher = RegistrationRepository(db).publisher_support(publisher_id)
    if (
        publisher is None
        or publisher.registration_code not in V01_PUBLISHER_CODES
        or publisher.registration_support_level != "V0_1"
        or publisher.registration_support_status != "SUPPORTED"
    ):
        raise AppError(
            403, "PUBLISHER_NOT_IN_V01_WHITELIST", "出版社不在 V0.1 支持范围"
        )
    journal = db.get(Journal, journal_id)
    if journal is None or journal.deleted_at is not None:
        raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
    if journal.publisher_id != publisher_id:
        raise AppError(409, "JOURNAL_PUBLISHER_MISMATCH", "期刊与出版社归属不一致")
    return publisher, journal


def _portal_host(portal: JournalSubmissionPortal) -> str:
    try:
        parsed = urlsplit(portal.final_url)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        raise AppError(
            403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
        ) from None
    secure_target = parsed.scheme.lower() == "https" and port in {None, 443}
    loopback_test_target = (
        os.environ.get("ENVIRONMENT") == "test"
        and parsed.scheme.lower() == "http"
        and host in {"127.0.0.1", "localhost"}
        and port is not None
    )
    if not host or not (secure_target or loopback_test_target):
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单")
    return host


def require_supported_registration_target(
    db: Session,
    publisher_id: str,
    journal_id: str,
    portal_id: str,
    platform_code: str,
) -> AdmissionResult:
    publisher, journal = _require_publisher_and_journal(db, publisher_id, journal_id)
    repository = RegistrationRepository(db)
    portal = repository.supported_portal(portal_id)
    if portal is None or portal.journal_id != journal_id:
        raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
    if portal.support_status != "SUPPORTED":
        raise AppError(409, "JOURNAL_ENDPOINT_NOT_SUPPORTED", "期刊入口尚未开放")
    if portal.verification_status != "VERIFIED":
        raise AppError(409, "JOURNAL_ENDPOINT_NOT_VERIFIED", "期刊入口尚未核验")
    if (
        not portal.adapter_code
        or not portal.adapter_version
        or portal.adapter_support_status != "SUPPORTED"
        or portal.platform_code != platform_code
    ):
        raise AppError(409, "PLATFORM_ADAPTER_NOT_SUPPORTED", "平台适配器尚未验收")
    host = _portal_host(portal)
    normalized_host = (portal.normalized_host or "").lower().rstrip(".")
    allowed_domains = {
        str(domain).lower().rstrip(".") for domain in portal.adapter_allowed_domains or []
    }
    if normalized_host != host or host not in allowed_domains:
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单")
    return AdmissionResult(publisher=publisher, journal=journal, portal=portal)


def require_generic_registration_target(
    db: Session,
    publisher_id: str,
    journal_id: str,
    portal_id: str,
) -> AdmissionResult:
    publisher = db.get(Publisher, publisher_id)
    if publisher is None or publisher.deleted_at is not None:
        raise AppError(403, "PUBLISHER_NOT_SUPPORTED", "出版社不存在或已删除")
    journal = db.get(Journal, journal_id)
    if journal is None or journal.deleted_at is not None:
        raise AppError(404, "RESOURCE_NOT_FOUND", "期刊不存在")
    if journal.publisher_id != publisher_id:
        raise AppError(409, "JOURNAL_PUBLISHER_MISMATCH", "期刊与出版社归属不一致")
    portal = db.get(JournalSubmissionPortal, portal_id)
    if portal is None or portal.journal_id != journal_id:
        raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
    if portal.automation_mode != "GENERIC_AI":
        raise AppError(
            409, "GENERIC_AUTOMATION_NOT_ALLOWED", "该入口未开放通用自动化"
        )
    if portal.support_status not in {"SUPPORTED", "TESTING"}:
        raise AppError(409, "JOURNAL_ENDPOINT_NOT_SUPPORTED", "期刊入口尚未开放")
    if portal.disabled_reason:
        raise AppError(409, "JOURNAL_ENDPOINT_DISABLED", "期刊入口已停用")
    host = _portal_host(portal)
    if (portal.normalized_host or "").lower().rstrip(".") != host:
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "期刊入口主机名不一致")
    trust_domains = tuple(portal.trust_domain_set or ())
    if not trust_domains or not host_allowed(host, trust_domains):
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在受信域内")
    return AdmissionResult(publisher=publisher, journal=journal, portal=portal)


def require_manual_registration_target(
    db: Session, publisher_id: str, journal_id: str, portal_id: str
) -> AdmissionResult:
    publisher, journal = _require_publisher_and_journal(db, publisher_id, journal_id)
    portal = RegistrationRepository(db).supported_portal(portal_id)
    if portal is None or portal.journal_id != journal_id:
        raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
    if portal.access_status != "MANUAL_REVIEW":
        raise AppError(409, "INVALID_TASK_STATE", "该入口不是人工复核入口")
    host = _portal_host(portal)
    if (portal.normalized_host or "").lower().rstrip(".") != host:
        raise AppError(403, "PLATFORM_DOMAIN_NOT_ALLOWED", "人工入口主机名不一致")
    return AdmissionResult(publisher=publisher, journal=journal, portal=portal)
