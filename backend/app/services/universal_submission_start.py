"""Create a universal AI submission and freeze its material in one transaction."""

from __future__ import annotations

import os
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.models import (
    Author,
    AuthorEmail,
    Journal,
    JournalAccount,
    JournalSubmissionPortal,
    Manuscript,
    ManuscriptAuthor,
    ManuscriptVersion,
    Submission,
    SubmissionFile,
    SubmissionStatusHistory,
    SubmissionTask,
    User,
    utc_now,
)
from app.schemas.submissions import SubmissionStart
from app.services.author_profile_values import preferred_affiliation
from app.services.manuscripts import ManuscriptService
from app.services.permissions import Permission
from app.services.storage import StorageService
from app.services.submission_preparation import (
    SubmissionPreparationService,
    canonical_payload_hash,
)
from app.services.submissions import SubmissionService, _not_found, _validation

_ALLOWED_FILE_SCAN_STATUSES = frozenset({"clean", "not_scanned"})


class UniversalSubmissionStartService(SubmissionService):
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str,
        *,
        storage: StorageService | None = None,
    ):
        super().__init__(db, user, request_id)
        self.storage = storage or StorageService()

    def _reuse_existing(
        self,
        existing: SubmissionTask,
        manuscript_id: str,
        payload: SubmissionStart,
    ) -> SubmissionTask:
        submission = self.db.get(Submission, existing.submission_id)
        manuscript = self.repository.get_manuscript(manuscript_id)
        if manuscript is None:
            raise _not_found()
        self._require_author(
            manuscript.owner_author_id,
            Permission.SUBMISSION_READ,
            Permission.SUBMISSION_MANAGE,
            Permission.SUBMISSION_PREPARE,
            Permission.CREDENTIAL_USE,
        )
        if (
            existing.adapter_code != "UNIVERSAL_AI"
            or submission is None
            or submission.author_id != manuscript.owner_author_id
            or submission.manuscript_id != manuscript_id
            or submission.journal_id != str(payload.journal_id)
            or (
                payload.portal_id is not None
                and existing.portal_id != str(payload.portal_id)
            )
            or (
                payload.journal_account_id is not None
                and existing.journal_account_id != str(payload.journal_account_id)
            )
        ):
            raise AppError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "相同幂等键已用于不同的 AI 投稿目标",
            )
        return existing

    @staticmethod
    def _validate_portal_url(portal: JournalSubmissionPortal) -> None:
        try:
            parsed = urlsplit(portal.final_url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise AppError(
                403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        secure = parsed.scheme.lower() == "https" and port in {None, 443}
        loopback_test = (
            os.environ.get("ENVIRONMENT") == "test"
            and parsed.scheme.lower() == "http"
            and host in {"127.0.0.1", "localhost"}
            and port is not None
        )
        if (
            not host
            or not (secure or loopback_test)
            or parsed.username is not None
            or parsed.password is not None
            or host != (portal.normalized_host or "").lower().rstrip(".")
        ):
            raise AppError(
                403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )

    def _resolve_portal(
        self, manuscript: Manuscript, journal: Journal | None, payload: SubmissionStart
    ) -> JournalSubmissionPortal:
        if journal is None:
            raise _not_found()
        candidates = self.repository.eligible_portals(journal.id, lock=True)
        if payload.portal_id is not None:
            selected = next(
                (item for item in candidates if item.id == str(payload.portal_id)),
                None,
            )
            if selected is None:
                raise AppError(
                    409, "JOURNAL_ENDPOINT_NOT_SUPPORTED", "投稿入口尚未核验或开放"
                )
            self._validate_portal_url(selected)
            return selected
        if not candidates:
            raise AppError(404, "JOURNAL_ENDPOINT_NOT_FOUND", "期刊入口不存在")
        if len(candidates) == 1:
            self._validate_portal_url(candidates[0])
            return candidates[0]
        with_accounts = [
            portal
            for portal in candidates
            if self.repository.portal_accounts(
                author_id=manuscript.owner_author_id, portal_id=portal.id
            )
        ]
        if len(with_accounts) != 1:
            raise AppError(
                409,
                "SUBMISSION_PORTAL_AMBIGUOUS",
                "目标期刊存在多个投稿入口，请明确选择",
            )
        self._validate_portal_url(with_accounts[0])
        return with_accounts[0]

    def _resolve_account(
        self,
        manuscript: Manuscript,
        portal: JournalSubmissionPortal,
        payload: SubmissionStart,
    ) -> JournalAccount:
        candidates = self.repository.portal_accounts(
            author_id=manuscript.owner_author_id, portal_id=portal.id
        )
        if payload.journal_account_id is not None:
            selected = next(
                (
                    item
                    for item in candidates
                    if item.id == str(payload.journal_account_id)
                ),
                None,
            )
            if selected is None:
                raise AppError(
                    422,
                    "SUBMISSION_ACCOUNT_NOT_REGISTERED",
                    "期刊账号与投稿作者、入口不匹配或不可用",
                )
        else:
            active = [item for item in candidates if item.status == "active"]
            choices = active or [
                item for item in candidates if item.status == "pending_verification"
            ]
            if not choices:
                raise AppError(
                    422,
                    "SUBMISSION_ACCOUNT_NOT_REGISTERED",
                    "稿件所有者尚未在该期刊注册并完成验证",
                )
            if len(choices) != 1:
                raise AppError(
                    409,
                    "SUBMISSION_ACCOUNT_AMBIGUOUS",
                    "目标期刊存在多个可用账号，请明确选择",
                )
            selected = choices[0]
        locked = self.repository.lock_account(selected.id)
        if (
            locked is None
            or locked.author_id != manuscript.owner_author_id
            or locked.portal_id != portal.id
            or locked.status not in {"active", "pending_verification"}
        ):
            raise AppError(
                422,
                "SUBMISSION_ACCOUNT_NOT_REGISTERED",
                "期刊账号与投稿作者、入口不匹配或不可用",
            )
        return locked

    def _current_or_create_version(self, manuscript: Manuscript) -> ManuscriptVersion:
        if manuscript.current_version_id is None:
            return ManuscriptService(
                self.db, self.user, self.request_id
            ).create_version_for_automation(manuscript)
        version = self.repository.get_version(manuscript.current_version_id, lock=True)
        if version is None:
            raise _validation("稿件当前版本不存在")
        return version

    @staticmethod
    def _validate_version(manuscript: Manuscript, version: ManuscriptVersion) -> None:
        if version.manuscript_id != manuscript.id:
            raise _validation("稿件版本与投稿稿件不匹配")

    def _freeze_files(self, version: ManuscriptVersion) -> list[dict[str, Any]]:
        rows = self.repository.current_files(version.id, lock=True)
        if not rows:
            raise _validation("当前稿件版本没有可用于投递的活动文件")
        frozen = []
        for record, file_type in rows:
            if (
                record.manuscript_version_id != version.id
                or record.integrity_status != "normal"
                or record.scan_status not in _ALLOWED_FILE_SCAN_STATUSES
            ):
                raise AppError(
                    409, "FILE_INTEGRITY_ERROR", "文件缺失或完整性校验失败"
                )
            descriptor = None
            try:
                integrity, descriptor = self.storage.open_verified(
                    record.storage_path, record.size_bytes, record.sha256
                )
            except (OSError, ValueError):
                integrity = "invalid"
            finally:
                if descriptor is not None:
                    os.close(descriptor)
            if integrity != "normal":
                raise AppError(
                    409, "FILE_INTEGRITY_ERROR", "文件缺失或完整性校验失败"
                )
            frozen.append(
                {
                    "manuscript_file_id": record.id,
                    "manuscript_version_id": version.id,
                    "purpose": file_type,
                    "original_filename": record.original_filename,
                    "size_bytes": record.size_bytes,
                    "sha256": record.sha256,
                }
            )
        return frozen

    def _authors_snapshot(self, manuscript_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            select(ManuscriptAuthor, Author)
            .join(Author, Author.id == ManuscriptAuthor.author_id)
            .where(
                ManuscriptAuthor.manuscript_id == manuscript_id,
                Author.deleted_at.is_(None),
                Author.status == "active",
            )
            .order_by(ManuscriptAuthor.position, ManuscriptAuthor.id)
        ).all()
        if not rows:
            raise _validation("稿件必须至少包含一名署名作者")
        snapshots = []
        for link, author in rows:
            email = self.db.scalar(
                select(AuthorEmail.email)
                .where(
                    AuthorEmail.author_id == author.id,
                    AuthorEmail.deleted_at.is_(None),
                    AuthorEmail.purpose.in_(["communication", "registration"]),
                    AuthorEmail.authorization_status == "authorized",
                    AuthorEmail.verification_status == "verified",
                )
                .order_by(AuthorEmail.is_primary.desc(), AuthorEmail.created_at.asc())
                .limit(1)
            )
            snapshots.append(
                {
                    "author_id": author.id,
                    "given_name": author.given_name or "",
                    "middle_name": author.middle_name or "",
                    "family_name": author.family_name or "",
                    "display_name": author.display_name,
                    "alternate_names": deepcopy(author.alternate_names),
                    "orcid": author.orcid or "",
                    "email": email or "",
                    "phone_country_code": author.phone_country_code or "",
                    "phone_number": author.phone_number or "",
                    "gender": author.gender or "",
                    "salutation": author.salutation or "",
                    "institution_name": preferred_affiliation(author),
                    "department": author.department_en or author.department_zh or "",
                    "position_title": (
                        author.professional_title_en
                        or author.professional_title_zh
                        or ""
                    ),
                    "address_line1": author.address_line1 or "",
                    "address_line2": author.address_line2 or "",
                    "city": author.city or "",
                    "region": author.region or "",
                    "postal_code": author.postal_code or "",
                    "country_code": author.country_code or "",
                    "position": link.position,
                    "is_corresponding": link.is_corresponding,
                }
            )
        return snapshots

    def start(self, manuscript_id: str, payload: SubmissionStart) -> SubmissionTask:
        if not get_settings().submission_ai_automation_enabled:
            raise AppError(409, "SUBMISSION_AI_DISABLED", "通用 AI 投稿未启用")
        manuscript_id = str(manuscript_id)
        try:
            manuscript = self.repository.lock_manuscript(manuscript_id)
            if manuscript is None:
                raise _not_found()
            if manuscript.status == "archived":
                raise AppError(
                    409, "INVALID_MANUSCRIPT_STATE", "归档稿件不能创建 AI 投稿任务"
                )
            self._require_author(
                manuscript.owner_author_id,
                Permission.SUBMISSION_READ,
                Permission.SUBMISSION_MANAGE,
                Permission.SUBMISSION_PREPARE,
                Permission.CREDENTIAL_USE,
            )
            existing = self.repository.task_by_idempotency(
                payload.idempotency_key, lock=True
            )
            if existing is not None:
                return self._reuse_existing(existing, manuscript_id, payload)
            journal = self.repository.get_journal(str(payload.journal_id), lock=True)
            if journal is None:
                raise _not_found()
            portal = self._resolve_portal(manuscript, journal, payload)
            account = self._resolve_account(manuscript, portal, payload)
            version = self._current_or_create_version(manuscript)
            self._validate_version(manuscript, version)
            files = self._freeze_files(version)
            authors = self._authors_snapshot(manuscript.id)
            submission = self.repository.reusable_submission(
                manuscript_id=manuscript.id,
                journal_id=journal.id,
                portal_id=portal.id,
            )
            if submission is None:
                submission = self.repository.add(
                    Submission(
                        manuscript_id=manuscript.id,
                        author_id=manuscript.owner_author_id,
                        journal_id=journal.id,
                        portal_id=portal.id,
                        round_number=self.repository.next_round_number(
                            manuscript_id=manuscript.id, journal_id=journal.id
                        ),
                        status="planned",
                        platform_code=journal.platform_code or portal.platform_code,
                        created_by=self.user.id,
                    )
                )
                self.db.flush()
            if self.repository.active_task(submission_id=submission.id) is not None:
                raise AppError(
                    409, "SUBMISSION_TASK_ACTIVE", "同一投稿已有活动或待核查任务"
                )
            if self.repository.active_task(account_id=account.id) is not None:
                raise AppError(
                    409, "JOURNAL_ACCOUNT_ACTIVE", "同一期刊账号已有活动或待核查任务"
                )
            request_material = {
                "manuscript_id": manuscript.id,
                "journal_id": journal.id,
                "portal_id": portal.id,
                "journal_account_id": account.id,
            }
            frozen_material = {
                **request_material,
                "manuscript_version_id": version.id,
                "metadata_snapshot": deepcopy(version.metadata_snapshot),
                "authors_snapshot": authors,
                "declarations": {},
                "files": files,
                "portal": {
                    "final_url": portal.final_url,
                    "normalized_host": portal.normalized_host,
                },
            }
            checkpoint = {
                "schema_version": 1,
                "phase": "AUTHENTICATE",
                "action_count": 0,
                "portal_url": portal.final_url,
                "normalized_host": portal.normalized_host,
            }
            task = SubmissionTask(
                submission_id=submission.id,
                manuscript_version_id=version.id,
                journal_account_id=account.id,
                portal_id=portal.id,
                task_type="SUBMISSION",
                task_status="PENDING",
                adapter_code="UNIVERSAL_AI",
                adapter_version="1.0.0",
                metadata_snapshot=deepcopy(version.metadata_snapshot),
                authors_snapshot=authors,
                declarations={},
                checkpoint=checkpoint,
                payload_hash=canonical_payload_hash(frozen_material),
                request_hash=canonical_payload_hash(request_material),
                idempotency_key=payload.idempotency_key,
                available_at=utc_now(),
                created_by=self.user.id,
            )
            self.db.add(task)
            self.db.flush()
            if account.status == "pending_verification":
                SubmissionPreparationService(
                    self.db, self.user, self.request_id
                ).link_required_registration(
                    submission=submission,
                    publisher_id=journal.publisher_id,
                    account=account,
                    portal=portal,
                    task=task,
                )
            self.db.add_all(
                [SubmissionFile(submission_task_id=task.id, **item) for item in files]
            )
            previous = submission.status
            submission.status = "preparing"
            self.repository.add_history(
                SubmissionStatusHistory(
                    submission_id=submission.id,
                    from_status=previous,
                    to_status="preparing",
                    source="automation",
                    task_id=task.id,
                    actor_user_id=self.user.id,
                    note="自动创建投稿目标并固定本次 AI 投递材料",
                )
            )
            self.audit.record(
                actor_user_id=self.user.id,
                actor_type="user",
                category="business",
                action="submission.start_ai",
                target_type="submission_task",
                target_id=task.id,
                author_id=submission.author_id,
                request_id=self.request_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "payload_hash": task.payload_hash,
                    "reused": False,
                },
                allowed_fields={"task_status", "payload_hash", "reused"},
            )
            self.db.commit()
            return task
        except IntegrityError:
            self.db.rollback()
            existing = self.repository.task_by_idempotency(payload.idempotency_key)
            if existing is not None:
                return self._reuse_existing(existing, manuscript_id, payload)
            raise AppError(
                409, "SUBMISSION_TASK_CONFLICT", "AI 投稿任务与现有任务冲突"
            ) from None
        except Exception:
            self.db.rollback()
            raise
