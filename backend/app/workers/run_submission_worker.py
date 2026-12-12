"""Build and run guarded Editorial Manager submission workers."""

from __future__ import annotations

import logging
import os
import signal
import socket
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from threading import Event
from urllib.parse import urlsplit

import keyring
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.automation.browser import AutomationBrowser
from app.automation.editorial_manager_config import EditorialManagerAdapterConfig
from app.automation.network_policy import BrowserNetworkPolicy, BrowserSecurityError
from app.automation.registry import AdapterRegistry
from app.core.config import get_settings
from app.core.database import create_mysql_engine
from app.models import JournalSubmissionPortal
from app.services.credentials import MacOSKeychainCredentialStore
from app.services.storage import StorageService
from app.workers.submission_worker import SubmissionWorker


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def validate_submission_portal(portal, *, allow_loopback: bool = False) -> None:
    if (
        portal.platform_code != "EDITORIAL_MANAGER"
        or portal.adapter_code != "EDITORIAL_MANAGER"
        or portal.support_status != "SUPPORTED"
        or portal.adapter_support_status != "SUPPORTED"
        or portal.verification_status != "VERIFIED"
    ):
        raise RuntimeError("unsupported Editorial Manager portal")
    raw_config = portal.adapter_capability_config or {}
    if raw_config.get("adapter_version") != portal.adapter_version:
        raise RuntimeError("Editorial Manager adapter version mismatch")
    try:
        EditorialManagerAdapterConfig.model_validate(raw_config)
        policy = BrowserNetworkPolicy(
            allowed_hosts=tuple(portal.adapter_allowed_domains or []),
            allow_loopback=allow_loopback,
            environment=os.environ.get("ENVIRONMENT", "development"),
        )
        policy.validate(portal.final_url)
        host = (urlsplit(portal.final_url).hostname or "").lower().rstrip(".")
    except BrowserSecurityError:
        raise RuntimeError("Editorial Manager portal domain is not allowed") from None
    except (ValidationError, ValueError):
        raise RuntimeError("invalid Editorial Manager portal configuration") from None
    if host != (portal.normalized_host or "").lower().rstrip("."):
        raise RuntimeError("Editorial Manager portal domain mismatch")


def validate_operational_portals(engine) -> None:
    with Session(bind=engine) as session:
        portals = session.scalars(
            select(JournalSubmissionPortal).where(
                JournalSubmissionPortal.platform_code == "EDITORIAL_MANAGER",
                JournalSubmissionPortal.adapter_code == "EDITORIAL_MANAGER",
                JournalSubmissionPortal.support_status == "SUPPORTED",
                JournalSubmissionPortal.adapter_support_status == "SUPPORTED",
            )
        ).all()
    for portal in portals:
        validate_submission_portal(
            portal,
            allow_loopback=get_settings().submission_automation_allow_loopback,
        )


def build_submission_worker_from_settings(*, engine=None, worker_id: str | None = None):
    settings = get_settings()
    if settings.submission_automation_allow_loopback and settings.environment != "test":
        raise RuntimeError("submission automation loopback is only allowed in tests")
    try:
        keyring.get_keyring()
    except Exception:
        raise RuntimeError("Keychain is unavailable for submission credentials") from None
    engine = engine or create_mysql_engine(settings.database_url)
    validate_operational_portals(engine)
    storage = StorageService()
    credentials = MacOSKeychainCredentialStore(
        service=settings.submission_keychain_service,
        storage_root=settings.storage_root,
    )
    registry = AdapterRegistry(
        browser_factory=AutomationBrowser,
        allow_loopback=settings.submission_automation_allow_loopback,
        enabled=settings.submission_em_automation_enabled,
    )
    return SubmissionWorker(
        engine,
        worker_id=worker_id or os.environ.get("SUBMISSION_WORKER_ID") or default_worker_id(),
        adapter_registry=registry,
        credential_store=credentials,
        storage=storage,
    )


def supervise_submission_workers(workers, stop: Event, *, poll_interval: float) -> None:
    if not workers:
        raise ValueError("at least one submission worker is required")
    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futures = [
            pool.submit(
                worker.run_forever,
                poll_interval=poll_interval,
                stop_event=stop,
            )
            for worker in workers
        ]
        wait(futures, return_when=FIRST_EXCEPTION)
        stop.set()
        for future in futures:
            future.result()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    engine = create_mysql_engine(settings.database_url)
    stop = Event()

    def request_stop(signum, frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    base_id = os.environ.get("SUBMISSION_WORKER_ID", default_worker_id())
    try:
        workers = [
            build_submission_worker_from_settings(
                engine=engine,
                worker_id=f"{base_id}:{index + 1}",
            )
            for index in range(settings.submission_worker_max_concurrency)
        ]
        supervise_submission_workers(
            workers,
            stop,
            poll_interval=settings.submission_worker_poll_interval,
        )
    finally:
        stop.set()
        engine.dispose()


if __name__ == "__main__":
    main()
