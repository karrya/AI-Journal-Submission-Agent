"""Freeze authorized submission material into one idempotent automation task."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.automation.editorial_manager_config import required_declaration_names
from app.models import (
    Author,
    AuthorAuthorization,
    JournalSubmissionPortal,
    ManuscriptAuthor,
    RegistrationTask,
    Submission,
    SubmissionFile,
    SubmissionStatusHistory,
    SubmissionTask,
    User,
    utc_now,
)
from app.schemas.submissions import SubmissionPrepare
from app.repositories.authorizations import AuthorizationRepository
from app.services.permissions import Permission
from app.services.registration_authorization import require_registration_consent
from app.services.storage import StorageService
from app.services.submission_automation import require_em_automation_enabled
from app.services.submissions import SubmissionService, _not_found, _validation

_PREPARE_AUDIT_FIELDS = frozenset(
    {"task_status", "current_step", "payload_hash", "reused"}
)
_SUPPORTED_PLATFORM = "EDITORIAL_MANAGER"
_ALLOWED_FILE_SCAN_STATUSES = frozenset({"clean", "not_scanned"})


def canonical_payload_hash(value: dict) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _idempotency_conflict() -> AppError:
    return AppError(
        409,
        "IDEMPOTENCY_CONFLICT",
        "相同幂等键已用于不同的准备材料",
    )


def _active_conflict(*, account: bool = False) -> AppError:
    if account:
        return AppError(
            409,
            "JOURNAL_ACCOUNT_ACTIVE",
            "同一期刊账号已有活动或待核查的自动化任务",
        )
    return AppError(
        409,
        "SUBMISSION_TASK_ACTIVE",
        "同一投稿已有活动或待核查的自动化任务",
    )


class SubmissionPreparationService(SubmissionService):
    def __init__(
        self,
        db: Session,
        user: User,
        request_id: str | None = None,
        *,
        storage: StorageService | None = None,
    ):
        super().__init__(db, user, request_id)
        self.storage = storage or StorageService()

    @staticmethod
    def _request_material(
        submission_id: str, payload: SubmissionPrepare
    ) -> dict[str, Any]:
        files = [
            {
                "manuscript_file_id": str(item.manuscript_file_id),
                "purpose": item.purpose,
            }
            for item in payload.files
        ]
        files.sort(key=lambda item: (item["purpose"], item["manuscript_file_id"]))
        return {
            "submission_id": submission_id,
            "manuscript_version_id": str(payload.manuscript_version_id),
            "journal_account_id": str(payload.journal_account_id),
            "declarations": dict(payload.declarations),
            "files": files,
        }

    @staticmethod
    def _required_declarations(capability_config: dict | None) -> set[str]:
        try:
            return set(required_declaration_names(capability_config))
        except ValueError:
            raise AppError(
                409,
                "PLATFORM_ADAPTER_NOT_SUPPORTED",
                "投稿适配器的声明配置无效",
            ) from None

    @staticmethod
    def _validate_supported_portal(
        submission: Submission, journal, portal
    ) -> JournalSubmissionPortal:
        if (
            journal is None
            or portal is None
            or portal.journal_id != submission.journal_id
            or submission.platform_code != _SUPPORTED_PLATFORM
            or portal.platform_code != _SUPPORTED_PLATFORM
            or (journal.platform_code or portal.platform_code) != _SUPPORTED_PLATFORM
        ):
            raise _validation("仅支持已匹配的 Editorial Manager 投稿目标")
        if (
            portal.support_status != "SUPPORTED"
            or portal.verification_status != "VERIFIED"
            or portal.access_status != "ACCESSIBLE"
        ):
            raise AppError(
                409, "JOURNAL_ENDPOINT_NOT_SUPPORTED", "投稿入口尚未核验或开放"
            )
        if (
            portal.adapter_code != _SUPPORTED_PLATFORM
            or not portal.adapter_version
            or portal.adapter_support_status != "SUPPORTED"
            or (portal.adapter_capability_config or {}).get("automation_enabled") is False
        ):
            raise AppError(
                409,
                "PLATFORM_ADAPTER_NOT_SUPPORTED",
                "Editorial Manager 自动化适配器尚未验收",
            )
        try:
            parsed = urlsplit(portal.final_url)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise AppError(
                403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标入口 URL 或端口不受信任"
            ) from None
        normalized_host = (portal.normalized_host or "").lower().rstrip(".")
        allowed_domains = {
            str(domain).lower().rstrip(".")
            for domain in portal.adapter_allowed_domains or []
        }
        if (
            parsed.scheme.lower() != "https"
            or port not in {None, 443}
            or not host
            or normalized_host != host
            or host not in allowed_domains
        ):
            raise AppError(
                403, "PLATFORM_DOMAIN_NOT_ALLOWED", "目标域名不在适配器白名单"
            )
        return portal

    def _authors_snapshot(
        self, manuscript_id: str, *, include_gender: bool = False
    ) -> list[dict[str, Any]]:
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
        return [
            {
                "author_id": author.id,
                "display_name": author.display_name,
                "alternate_names": deepcopy(author.alternate_names),
                **({"gender": author.gender} if include_gender else {}),
                "position": link.position,
                "is_corresponding": link.is_corresponding,
            }
            for link, author in rows
        ]

    def _verify_file(self, record) -> None:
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

    def _reject_active(self, submission_id: str, account_id: str) -> None:
        if self.repository.active_task(submission_id=submission_id) is not None:
            raise _active_conflict()
        if self.repository.active_task(account_id=account_id) is not None:
            raise _active_conflict(account=True)

    def _reuse_existing(
        self,
        existing: SubmissionTask,
        *,
        submission_id: str,
        request_hash: str,
    ) -> SubmissionTask:
        if existing.submission_id != submission_id or existing.request_hash != request_hash:
            self.db.rollback()
            raise _idempotency_conflict()
        self.db.commit()
        return existing

    def link_required_registration(
        self,
        *,
        submission: Submission,
        publisher_id: str,
        account,
        portal: JournalSubmissionPortal,
        task: SubmissionTask,
    ) -> None:
        active_grants = AuthorizationRepository.active_grant_query(
            user_id=self.user.id,
            author_id=submission.author_id,
            permission="account:register",
            now_utc=utc_now(),
        )
        candidates = self.db.scalars(
            select(AuthorAuthorization)
            .where(AuthorAuthorization.id.in_(active_grants))
            .order_by(AuthorAuthorization.created_at, AuthorAuthorization.id)
        )
        authorization_id = None
        for candidate in candidates:
            try:
                require_registration_consent(
                    self.db,
                    self.user,
                    submission.author_id,
                    candidate.id,
                    {"account:register", "credential:use"},
                    self.request_id,
                )
            except AppError:
                continue
            authorization_id = candidate.id
            break
        if authorization_id is None:
            raise AppError(
                403,
                "AUTHORIZATION_INVALID",
                "缺少可用于账号注册和凭据使用的有效作者授权",
            )
        registration = RegistrationTask(
            author_id=submission.author_id,
            publisher_id=publisher_id,
            journal_id=submission.journal_id,
            portal_id=portal.id,
            submission_id=submission.id,
            journal_account_id=account.id,
            authorization_id=authorization_id,
            platform_code=portal.platform_code,
            adapter_code=portal.adapter_code,
            adapter_version=portal.adapter_version,
            task_status="PENDING",
            idempotency_key=f"submission-registration-{task.id}-{uuid4()}",
            created_by=self.user.id,
            available_at=utc_now(),
        )
        self.db.add(registration)
        self.db.flush()
        task.registration_task_id = registration.id
        task.task_status = "NEEDS_MANUAL_ACTION"
        task.current_step = "WAITING_FOR_ACCOUNT_REGISTRATION"

    def prepare(self, submission_id: str, payload: SubmissionPrepare) -> SubmissionTask:
        require_em_automation_enabled()
        submission_id = str(submission_id)
        request_material = self._request_material(submission_id, payload)
        request_hash = canonical_payload_hash(request_material)
        try:
            submission = self.repository.get(submission_id, lock=True)
            if submission is None:
                raise _not_found()
            self._require_author(
                submission.author_id,
                Permission.SUBMISSION_PREPARE,
                Permission.CREDENTIAL_USE,
            )
            manuscript = self.repository.lock_manuscript(submission.manuscript_id)
            if manuscript is None:
                raise _not_found()
            existing = self.repository.task_by_idempotency(
                payload.idempotency_key, lock=True
            )
            if existing is not None:
                return self._reuse_existing(
                    existing,
                    submission_id=submission_id,
                    request_hash=request_hash,
                )
            if manuscript.status == "archived":
                raise AppError(
                    409, "INVALID_MANUSCRIPT_STATE", "归档稿件不能创建准备任务"
                )
            if manuscript.owner_author_id != submission.author_id:
                raise _validation("投稿作者与稿件所有者不匹配")
            if submission.status not in {"planned", "preparing", "revision_requested"}:
                raise AppError(
                    409, "INVALID_SUBMISSION_STATE", "当前投稿状态不能创建准备任务"
                )

            account = self.repository.lock_account(str(payload.journal_account_id))
            if (
                account is None
                or account.author_id != submission.author_id
                or account.portal_id != submission.portal_id
                or account.status not in {"active", "pending_verification"}
            ):
                raise _validation("期刊账号与投稿作者、入口不匹配或不可用")
            self._reject_active(submission.id, account.id)

            journal = self.repository.get_journal(submission.journal_id, lock=True)
            portal = self.repository.get_portal(submission.portal_id, lock=True)
            portal = self._validate_supported_portal(submission, journal, portal)
            version = self.repository.get_version(
                str(payload.manuscript_version_id), lock=True
            )
            if version is None or version.manuscript_id != submission.manuscript_id:
                raise _validation("稿件版本与投稿稿件不匹配")

            required = self._required_declarations(portal.adapter_capability_config)
            if any(payload.declarations.get(name) is not True for name in required):
                raise _validation("缺少必需声明或声明未明确同意")
            purposes = [item.purpose for item in payload.files]
            if len(set(purposes)) != len(purposes):
                raise _validation("同一任务的文件用途不能重复")
            file_ids = [str(item.manuscript_file_id) for item in payload.files]
            if len(set(file_ids)) != len(file_ids):
                raise _validation("同一文件不能在任务中重复添加")
            records = self.repository.list_files(file_ids, lock=True)
            files_by_id = {record.id: record for record in records}
            if len(records) != len(file_ids):
                raise _validation("部分稿件文件不存在")

            frozen_files = []
            for item in sorted(payload.files, key=lambda value: value.purpose):
                record = files_by_id[str(item.manuscript_file_id)]
                if (
                    record.manuscript_id != submission.manuscript_id
                    or record.manuscript_version_id != version.id
                    or record.deleted_at is not None
                    or record.status != "active"
                    or record.integrity_status != "normal"
                    or record.scan_status not in _ALLOWED_FILE_SCAN_STATUSES
                ):
                    raise _validation("文件不属于冻结版本或文件状态不可用")
                self._verify_file(record)
                frozen_files.append(
                    {
                        "manuscript_file_id": record.id,
                        "manuscript_version_id": version.id,
                        "purpose": item.purpose,
                        "original_filename": record.original_filename,
                        "size_bytes": record.size_bytes,
                        "sha256": record.sha256,
                    }
                )

            metadata_snapshot = deepcopy(version.metadata_snapshot)
            capability_config = portal.adapter_capability_config or {}
            selectors = capability_config.get("selectors", {})
            include_gender = isinstance(selectors, dict) and "author_gender" in selectors
            authors_snapshot = self._authors_snapshot(
                manuscript.id, include_gender=include_gender
            )
            if include_gender:
                for author in authors_snapshot:
                    if author.get("gender") not in {"male", "female", "other"}:
                        raise AppError(
                            422,
                            "SUBMISSION_PROFILE_INCOMPLETE",
                            f"作者 {author['author_id']} 缺少有效的明确性别",
                        )
            declarations = deepcopy(payload.declarations)
            frozen_payload = {
                **request_material,
                "metadata_snapshot": metadata_snapshot,
                "authors_snapshot": authors_snapshot,
                "account": {
                    "id": account.id,
                    "author_id": account.author_id,
                    "portal_id": account.portal_id,
                    "normalized_login_name": account.normalized_login_name,
                },
                "portal": {
                    "id": portal.id,
                    "journal_id": portal.journal_id,
                    "final_url": portal.final_url,
                    "adapter_code": portal.adapter_code,
                    "adapter_version": portal.adapter_version,
                },
                "files": frozen_files,
            }
            task = SubmissionTask(
                submission_id=submission.id,
                manuscript_version_id=version.id,
                journal_account_id=account.id,
                portal_id=portal.id,
                task_type="SUBMISSION",
                task_status="PENDING",
                adapter_code=portal.adapter_code,
                adapter_version=portal.adapter_version,
                metadata_snapshot=metadata_snapshot,
                authors_snapshot=authors_snapshot,
                declarations=declarations,
                checkpoint={},
                payload_hash=canonical_payload_hash(frozen_payload),
                request_hash=request_hash,
                idempotency_key=payload.idempotency_key,
                available_at=utc_now(),
                created_by=self.user.id,
            )
            self.db.add(task)
            self.db.flush()
            if account.status == "pending_verification":
                assert journal is not None
                self.link_required_registration(
                    submission=submission,
                    publisher_id=journal.publisher_id,
                    account=account,
                    portal=portal,
                    task=task,
                )
            self.db.add_all(
                [
                    SubmissionFile(
                        submission_task_id=task.id,
                        **file_snapshot,
                    )
                    for file_snapshot in frozen_files
                ]
            )
            previous_status = submission.status
            submission.status = "preparing"
            if previous_status != "preparing":
                self.repository.add_history(
                    SubmissionStatusHistory(
                        submission_id=submission.id,
                        from_status=previous_status,
                        to_status="preparing",
                        source="automation",
                        task_id=task.id,
                        actor_user_id=self.user.id,
                        note="冻结投稿材料并创建自动化准备任务",
                    )
                )
            self.audit.record(
                actor_user_id=self.user.id,
                actor_type="user",
                category="business",
                action="submission.prepare",
                target_type="submission_task",
                target_id=task.id,
                author_id=submission.author_id,
                request_id=self.request_id,
                result="success",
                after={
                    "task_status": task.task_status,
                    "current_step": task.current_step,
                    "payload_hash": task.payload_hash,
                    "reused": False,
                },
                allowed_fields=_PREPARE_AUDIT_FIELDS,
            )
            self.db.commit()
            return task
        except IntegrityError:
            self.db.rollback()
            existing = self.repository.task_by_idempotency(
                payload.idempotency_key, lock=True
            )
            if existing is not None:
                return self._reuse_existing(
                    existing,
                    submission_id=submission_id,
                    request_hash=request_hash,
                )
            if self.repository.active_task(submission_id=submission_id) is not None:
                self.db.rollback()
                raise _active_conflict() from None
            if self.repository.active_task(
                account_id=str(payload.journal_account_id)
            ) is not None:
                self.db.rollback()
                raise _active_conflict(account=True) from None
            self.db.rollback()
            raise AppError(
                409, "SUBMISSION_TASK_CONFLICT", "准备任务与现有任务冲突"
            ) from None
        except Exception:
            self.db.rollback()
            raise
