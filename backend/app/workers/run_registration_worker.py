import os
import signal
import socket
from threading import Event

from app.automation.registration_adapters import LabelFormRegistrationAdapter
from app.automation.registration_ai import AIRegistrationAdapter
from app.automation.registration_challenge import RegistrationChallengeWaiter
from app.automation.registration_completion import RegistrationCompletionService
from app.automation.registration_data import RegistrationDataProvider
from app.automation.registration_email import (
    EmailVerificationService,
    ImapMailboxClient,
)
from app.automation.registration_mailbox_credentials import (
    KeychainMailboxCredentialStore,
)
from app.automation.registration_executor import RegistrationAutomationExecutor
from app.automation.registration_model import RegistrationModelClient
from app.automation.registration_preflight import RegistrationAdapterRegistry, RegistrationPreflight
from app.core.config import get_settings
from app.core.database import create_mysql_engine
from app.crawlers.url_security import SafeHttpClient
from app.workers.registration_worker import RegistrationWorker


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def ensure_registration_policy(settings) -> None:
    if not settings.registration_respect_robots:
        raise RuntimeError("REGISTRATION_RESPECT_ROBOTS=false 不允许执行注册任务")


def main() -> None:
    settings = get_settings()
    ensure_registration_policy(settings)
    engine = create_mysql_engine(settings.database_url)
    stop = Event()

    def request_stop(signum, frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    registry = RegistrationAdapterRegistry()
    url_checker = SafeHttpClient(proxy_url=settings.registration_proxy_url)
    email_verifier = None
    if settings.registration_mailbox_enabled:
        email_verifier = EmailVerificationService(
            imap_client=ImapMailboxClient(
                timeout=settings.registration_imap_timeout_seconds
            ),
            credential_store=KeychainMailboxCredentialStore(),
            poll_seconds=settings.registration_email_poll_seconds,
        )
    challenge_waiter = RegistrationChallengeWaiter(
        poll_seconds=settings.registration_challenge_poll_seconds,
        timeout_seconds=settings.registration_challenge_timeout_seconds,
    )
    completion = RegistrationCompletionService(
        email_verifier=email_verifier,
        email_timeout_seconds=settings.registration_email_timeout_seconds,
        challenge_waiter=challenge_waiter,
    )
    registry.register(
        "LABEL_FORM",
        "1.0.0",
        LabelFormRegistrationAdapter(completion=completion),
    )
    ai_adapter = None
    if (
        settings.ai_registration_enabled
        or settings.registration_generic_ai_enabled
    ) and settings.kimi_api_key:
        ai_adapter = AIRegistrationAdapter(
            model=RegistrationModelClient(
                timeout=settings.registration_model_timeout_seconds
            ),
            max_steps=settings.ai_registration_max_steps,
            timeout_seconds=settings.ai_registration_timeout_seconds,
            email_verifier=email_verifier,
            email_timeout_seconds=settings.registration_email_timeout_seconds,
            completion=completion,
            terms_authorized=settings.registration_terms_authorized,
        )
    automation_executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(
            adapters=registry,
            url_checker=url_checker,
            ai_adapter=ai_adapter,
            ai_enabled=settings.ai_registration_enabled,
            generic_ai_enabled=settings.registration_generic_ai_enabled,
        ),
        provider=RegistrationDataProvider(),
        adapters=registry,
        url_checker=url_checker,
        ai_adapter=(
            ai_adapter if settings.ai_registration_enabled else None
        ),
        browser_locale=settings.registration_browser_locale,
        browser_timezone=settings.registration_browser_timezone,
        proxy_url=settings.registration_proxy_url,
        generic_ai_enabled=settings.registration_generic_ai_enabled,
        manual_cdp_fallback=True,
    )
    worker = RegistrationWorker(
        engine,
        worker_id=os.environ.get("REGISTRATION_WORKER_ID", default_worker_id()),
    )
    worker.executor = lambda task, session: automation_executor.execute(
        task,
        session,
        lambda checkpoint: worker.save_checkpoint(task.id, checkpoint),
    )
    try:
        worker.run_forever(
            poll_interval=float(
                os.environ.get(
                    "REGISTRATION_POLL_INTERVAL", settings.discovery_poll_interval
                )
            ),
            stop_event=stop,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
