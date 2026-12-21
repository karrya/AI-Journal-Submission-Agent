import hashlib
from typing import Protocol

import keyring
from sqlalchemy import select

from app.automation.registration_checkpoint import merge_automation_checkpoint
from app.automation.registration_contracts import RegistrationAutomationError, RegistrationData
from app.automation.registration_email import MailboxAuthorizationConfig
from app.models import (
    Author,
    AuthorEmail,
    AuthorInstitution,
    Institution,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    RegistrationMailboxAuthorization,
    utc_now,
)
from app.security.author_passwords import decrypt_author_password
from app.services.author_profile_values import preferred_affiliation
from app.services.audit import AuditService

KEYCHAIN_SERVICE = "ai-journal-submission-agent"
AUTHOR_REGISTRATION_PASSWORD_PREFIX = "author-registration:"


def author_registration_password_reference(author_id: str) -> str:
    return f"{AUTHOR_REGISTRATION_PASSWORD_PREFIX}{author_id}"


class RegistrationCredentialStore(Protocol):
    def put(self, *, login_name: str, secret: str) -> str: ...

    def get(self, reference: str) -> str | None: ...

    def delete(self, reference: str) -> None: ...


class KeychainRegistrationCredentialStore:
    def put(self, *, login_name: str, secret: str) -> str:
        keyring.set_password(KEYCHAIN_SERVICE, login_name, secret)
        return login_name

    def get(self, reference: str) -> str | None:
        return keyring.get_password(KEYCHAIN_SERVICE, reference)

    def delete(self, reference: str) -> None:
        keyring.delete_password(KEYCHAIN_SERVICE, reference)


class RegistrationDataProvider:
    def __init__(self, *, store: RegistrationCredentialStore | None = None):
        self.store = store or KeychainRegistrationCredentialStore()

    def _load_legacy_verified_email(self, task, session) -> str | None:
        registration_email = session.scalar(
            select(AuthorEmail)
            .where(
                AuthorEmail.author_id == task.author_id,
                AuthorEmail.purpose == "registration",
                AuthorEmail.authorization_status == "authorized",
                AuthorEmail.verification_status == "verified",
                AuthorEmail.deleted_at.is_(None),
            )
            .order_by(AuthorEmail.is_primary.desc(), AuthorEmail.created_at.asc())
            .limit(1)
        )
        return registration_email.email if registration_email is not None else None

    def load(self, task, session) -> RegistrationData:
        author = session.get(Author, task.author_id)
        portal = session.get(JournalSubmissionPortal, task.portal_id)
        journal = (
            session.get(Journal, portal.journal_id) if portal is not None else None
        )
        publisher = (
            session.get(Publisher, journal.publisher_id)
            if journal is not None and journal.publisher_id is not None
            else None
        )
        if author is None or portal is None:
            raise RegistrationAutomationError(
                "REGISTRATION_DATA_INCOMPLETE", "注册所需的作者或入口资料不完整"
            )
        if task.registration_email_id is not None:
            if (
                not task.registration_email_snapshot
                or not task.registration_email_confirmed_by
                or not task.registration_email_confirmed_at
                or not task.registration_email_hash
            ):
                raise RegistrationAutomationError(
                    "REGISTRATION_DATA_INCOMPLETE", "注册邮箱确认证据不完整"
                )
            expected_hash = hashlib.sha256(
                task.registration_email_snapshot.encode("utf-8")
            ).hexdigest()
            if expected_hash != task.registration_email_hash:
                raise RegistrationAutomationError(
                    "REGISTRATION_DATA_INCOMPLETE", "注册邮箱快照与确认摘要不一致"
                )
            login_name = task.registration_email_snapshot
        else:
            login_name = self._load_legacy_verified_email(task, session)
        if login_name is None or not author.given_name or not author.family_name:
            raise RegistrationAutomationError(
                "REGISTRATION_DATA_INCOMPLETE", "注册所需的姓名或已授权注册邮箱不完整"
            )

        institution_link = session.scalar(
            select(AuthorInstitution)
            .where(
                AuthorInstitution.author_id == author.id,
                AuthorInstitution.deleted_at.is_(None),
            )
            .order_by(
                AuthorInstitution.is_current.desc(),
                AuthorInstitution.display_order.asc(),
                AuthorInstitution.created_at.asc(),
            )
            .limit(1)
        )
        institution = (
            session.get(Institution, institution_link.institution_id)
            if institution_link is not None
            else None
        )

        mailbox = (
            session.get(
                RegistrationMailboxAuthorization,
                task.mailbox_authorization_id,
            )
            if task.mailbox_authorization_id
            else None
        )
        mailbox_config = (
            MailboxAuthorizationConfig(
                mailbox_email=mailbox.mailbox_email,
                imap_host=mailbox.imap_host,
                imap_port=mailbox.imap_port,
                use_tls=mailbox.use_tls,
                username=mailbox.username,
                credential_ref=mailbox.credential_ref,
            )
            if mailbox is not None and mailbox.status == "ACTIVE"
            else None
        )

        def revalidate_mailbox() -> bool:
            if task.mailbox_authorization_id is None:
                return False
            row = session.get(
                RegistrationMailboxAuthorization,
                task.mailbox_authorization_id,
            )
            return row is not None and row.status == "ACTIVE"

        def record_mailbox_read(
            message_id_hash: str,
            sender_domain: str,
            artifact_kind: str,
        ) -> None:
            if task.mailbox_authorization_id is None:
                return
            row = session.get(
                RegistrationMailboxAuthorization,
                task.mailbox_authorization_id,
            )
            if row is None:
                return
            row.last_used_at = utc_now()
            AuditService(session).record(
                actor_user_id=None,
                actor_type="system",
                category="business",
                action="registration.mailbox.read",
                target_type="registration_mailbox_authorization",
                target_id=row.id,
                author_id=row.author_id,
                request_id=f"registration-worker:{task.id}",
                result="success",
                after={
                    "message_id_hash": message_id_hash,
                    "sender_domain": sender_domain,
                    "artifact_kind": artifact_kind,
                },
                allowed_fields={
                    "message_id_hash",
                    "sender_domain",
                    "artifact_kind",
                },
            )

        credential_reference = f"registration:{task.id}"
        secret: str | None
        if author.registration_password_ciphertext:
            secret = decrypt_author_password(
                author.registration_password_ciphertext
            )
        else:
            secret = self.store.get(
                author_registration_password_reference(author.id)
            )
        if secret is None:
            secret = self.store.get(credential_reference)
        if secret is None:
            raise RegistrationAutomationError(
                "REGISTRATION_DATA_INCOMPLETE", "作者注册密码未设置"
            )
        preferred = preferred_affiliation(author)
        checkpoint = merge_automation_checkpoint(task.automation_checkpoint, {})
        for field in (
            "current_step",
            "last_external_action",
            "external_evidence_ref",
            "browser_handoff_id",
            "email_message_hash",
        ):
            value = getattr(task, field)
            if value is not None:
                checkpoint[field] = value
        return RegistrationData(
            task_id=task.id,
            login_name=login_name,
            secret=secret,
            profile={
                "given_name": author.given_name,
                "middle_name": author.middle_name or "",
                "family_name": author.family_name,
                "display_name": author.display_name,
                "orcid": author.orcid or "",
                "salutation": author.salutation or "",
                "phone_country_code": author.phone_country_code or "",
                "phone_number": author.phone_number or "",
                "institution_name": (
                    preferred
                    if preferred
                    else (institution.name if institution else "")
                ),
                "department": (
                    (author.department_en or author.department_zh or "")
                    if preferred
                    else (institution_link.department if institution_link else "")
                    or author.department_en
                    or author.department_zh
                    or ""
                ),
                "position_title": (
                    (author.professional_title_en or author.professional_title_zh or "")
                    if preferred
                    else (institution_link.position_title if institution_link else "")
                    or author.professional_title_en
                    or author.professional_title_zh
                    or ""
                ),
                "address_line1": author.address_line1 or "",
                "address_line2": author.address_line2 or "",
                "city": (
                    author.city or ""
                    if preferred
                    else (institution.city if institution else "") or author.city or ""
                ),
                "region": (
                    author.region or ""
                    if preferred
                    else (institution.region if institution else "") or author.region or ""
                ),
                "postal_code": (
                    author.postal_code or ""
                    if preferred
                    else (institution.postal_code if institution else "")
                    or author.postal_code
                    or ""
                ),
                "country_code": (
                    author.country_code or ""
                    if preferred
                    else (institution.country_code if institution else "")
                    or author.country_code
                    or ""
                ),
                "degree_en": author.degree_en or "",
                "degree_zh": author.degree_zh or "",
                "professional_title_en": author.professional_title_en or "",
                "professional_title_zh": author.professional_title_zh or "",
                "gender": author.gender or "",
                "title": (
                    author.professional_title_en
                    or author.professional_title_zh
                    or ""
                ),
            },
            portal_url=portal.final_url,
            allowed_hosts=tuple(portal.adapter_allowed_domains or []),
            trust_domains=(
                tuple(portal.trust_domain_set or [])
                if portal.automation_mode == "GENERIC_AI"
                else ()
            ),
            email_trust_domains=tuple(portal.trust_domain_set or []),
            adapter_code=portal.adapter_code or "",
            adapter_version=portal.adapter_version or "",
            checkpoint=checkpoint,
            publisher_code=(publisher.registration_code or "") if publisher else "",
            mailbox=mailbox_config,
            mailbox_revalidate=revalidate_mailbox,
            mailbox_on_read=record_mailbox_read,
            task_started_at=task.started_at or task.created_at,
            email_message_hash=task.email_message_hash,
        )
