"""Atomic aggregate persistence for author identity, primary email, and password."""

from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Author, AuthorEmail, User
from app.repositories.authors import AuthorRepository, EmailRepository
from app.schemas.authors import (
    AuthorProfileCreate,
    AuthorProfileResponse,
    AuthorProfileUpdate,
    AuthorResponse,
)
from app.security.author_passwords import encrypt_author_password
from app.services.authors import AuthorService, DomainService, normalize_comparison
from app.services.permissions import Permission

ProfilePayload = AuthorProfileCreate | AuthorProfileUpdate


class AuthorProfileService(DomainService):
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str,
        *,
        credential_store=None,
    ):
        super().__init__(db, user, request_id)
        self.repository = AuthorRepository(db)
        self.emails = EmailRepository(db)
        self.author_service = AuthorService(
            db, user, request_id, credential_store=credential_store
        )

    @staticmethod
    def _english_display_name(author: Author) -> str | None:
        for variant in author.alternate_names:
            language = str(variant.get("language") or "").casefold()
            if language == "en" or language.startswith("en-"):
                display_name = variant.get("display_name")
                if display_name:
                    return str(display_name)
        return None

    def _password_is_set(self, author: Author) -> bool:
        return self.author_service._stored_registration_password(author) is not None

    def _response(
        self,
        author: Author,
        email: AuthorEmail | None,
        *,
        include_phone: bool,
        base: AuthorResponse | None = None,
    ) -> AuthorProfileResponse:
        values = (
            base.model_dump()
            if base is not None
            else self.author_service._response(
                author, include_phone=include_phone
            ).model_dump()
        )
        values.update(
            english_display_name=self._english_display_name(author),
            primary_email=email.email if email else None,
            email_verification_status=email.verification_status if email else None,
            email_authorization_status=email.authorization_status if email else None,
            registration_password_set=self._password_is_set(author),
        )
        return AuthorProfileResponse(**values)

    def _author_values(
        self, payload: ProfilePayload, existing: Author | None
    ) -> dict[str, Any]:
        values = payload.model_dump(
            exclude_unset=existing is not None,
            exclude={
                "english_display_name",
                "primary_email",
                "email_authorized",
                "registration_password",
                "confirm_identity_change",
                "confirm_email_binding",
            }
        )
        alternate_names = [
            dict(variant) for variant in (existing.alternate_names if existing else [])
        ]
        canonical_index = next(
            (
                index
                for index, variant in enumerate(alternate_names)
                if str(variant.get("language") or "").casefold() == "en"
                or str(variant.get("language") or "").casefold().startswith("en-")
            ),
            None,
        )
        if canonical_index is None:
            alternate_names.append(
                {"language": "en", "display_name": payload.english_display_name}
            )
        else:
            alternate_names[canonical_index]["display_name"] = (
                payload.english_display_name
            )
        values["alternate_names"] = alternate_names
        return self.author_service._normalized_values(values)

    def _upsert_primary_email(
        self, author: Author, payload: ProfilePayload
    ) -> AuthorEmail:
        original = str(payload.primary_email).strip()
        normalized = normalize_comparison(original)
        email = self.emails.primary_for_author(author.id)
        if email is None:
            email = AuthorEmail(
                author_id=author.id,
                email=original,
                normalized_email=normalized,
                purpose="registration",
                is_primary=True,
                verification_status="unverified",
                authorization_status="unconfirmed",
                created_by=self.user.id,
            )
            self.emails.add(email)
        elif email.normalized_email != normalized:
            email.email = original
            email.normalized_email = normalized
            email.verification_status = "unverified"
        else:
            email.email = original
        email.purpose = "registration"
        email.is_primary = True
        email.authorization_status = (
            "authorized" if payload.email_authorized else "unconfirmed"
        )
        self.db.flush()
        self._business_audit(
            action="author.profile.email.save",
            target_type="author_email",
            target_id=email.id,
            author_id=author.id,
            after={
                "purpose": email.purpose,
                "is_primary": email.is_primary,
                "verification_status": email.verification_status,
                "authorization_status": email.authorization_status,
            },
        )
        self._sensitive_audit(author_id=author.id, category="email")
        return email

    def _audit_password(self, author: Author, *, before: bool) -> None:
        self._business_audit(
            action="author.registration_password.set",
            target_type="author",
            target_id=author.id,
            author_id=author.id,
            before={"set": before},
            after={"set": True},
        )

    def create(self, payload: AuthorProfileCreate) -> AuthorProfileResponse:
        self._require_admin()
        values = self._author_values(payload, None)
        author = Author(**values, created_by=self.user.id)
        try:
            self.repository.add(author)
            self.db.flush()
            email = self._upsert_primary_email(author, payload)
            author.registration_password_ciphertext = encrypt_author_password(
                payload.registration_password
            )
            self.db.flush()
            self._business_audit(
                action="author.profile.create",
                target_type="author",
                target_id=author.id,
                author_id=author.id,
                after=self.author_service._safe_summary(values),
            )
            self._audit_password(author, before=False)
            response = self._response(author, email, include_phone=True)
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise AppError(
                409,
                "AUTHOR_PROFILE_CONFLICT",
                "作者 ORCID 或主邮箱与现有记录冲突",
            ) from None
        except Exception:
            self.db.rollback()
            raise
        self.author_service._delete_legacy_registration_password(author.id)
        return response

    def get(self, author_id: str) -> AuthorProfileResponse:
        author = self._require_author(
            author_id,
            Permission.AUTHOR_PROFILE_READ,
            Permission.AUTHOR_EMAIL_READ,
        )
        email = self.emails.primary_for_author(author.id)
        include_phone = self._can(author.id, Permission.AUTHOR_PHONE_READ)
        base = self.author_service._phone_response(
            author, known_permission=include_phone
        )
        if email is not None:
            self._sensitive_audit(author_id=author.id, category="email")
        response = self._response(
            author, email, include_phone=include_phone, base=base
        )
        if self.db.new:
            self._commit()
        return response

    def update(
        self, author_id: str, payload: AuthorProfileUpdate
    ) -> AuthorProfileResponse:
        author = self._require_author(
            author_id,
            Permission.AUTHOR_PROFILE_UPDATE,
            Permission.AUTHOR_PROFILE_READ,
            Permission.AUTHOR_EMAIL_READ,
        )
        password_before = self._password_is_set(author)
        if payload.registration_password is None and not password_before:
            raise AppError(
                422,
                "REGISTRATION_PASSWORD_REQUIRED",
                "请先设置作者投稿平台注册密码",
            )
        values = self._author_values(payload, author)
        include_phone = self._can(author.id, Permission.AUTHOR_PHONE_READ)
        if not include_phone:
            values.pop("phone_country_code", None)
            values.pop("phone_number", None)
        before = {
            key: getattr(author, key)
            for key in values
            if key in self.author_service.SAFE_FIELDS
        }
        try:
            for key, value in values.items():
                setattr(author, key, value)
            self.db.flush()
            email = self._upsert_primary_email(author, payload)
            if payload.registration_password is not None:
                author.registration_password_ciphertext = encrypt_author_password(
                    payload.registration_password
                )
                self.db.flush()
                self._audit_password(author, before=password_before)
            self._business_audit(
                action="author.profile.update",
                target_type="author",
                target_id=author.id,
                author_id=author.id,
                before=self.author_service._safe_summary(before),
                after=self.author_service._safe_summary(values),
            )
            response = self._response(
                author, email, include_phone=include_phone
            )
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise AppError(
                409,
                "AUTHOR_PROFILE_CONFLICT",
                "作者 ORCID 或主邮箱与现有记录冲突",
            ) from None
        except Exception:
            self.db.rollback()
            raise
        if payload.registration_password is not None:
            self.author_service._delete_legacy_registration_password(author.id)
        return response
