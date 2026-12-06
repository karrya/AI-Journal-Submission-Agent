from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_registration_data import FakeCredentialStore

from app.automation.registration_contracts import (
    RegistrationData,
    RegistrationReceipt,
    registration_handoff,
)
from app.automation.registration_data import RegistrationDataProvider
from app.automation.registration_executor import RegistrationAutomationExecutor
from app.models import (
    Author,
    AuthorAuthorization,
    AuthorEmail,
    Journal,
    JournalSubmissionPortal,
    Publisher,
    RegistrationTask,
    utc_now,
)
from app.schemas.registration import RegistrationTaskCreate
from app.services.registration import RegistrationService
from app.workers.registration_worker import (
    RegistrationExecutionError,
    RegistrationExecutionResult,
    RegistrationWorker,
    TaskLeaseLost,
)
from app.workers.run_registration_worker import default_worker_id


@pytest.fixture
def registration_records(db_session, operator):
    now = utc_now()
    author = Author(display_name="Worker Author", alternate_names=[])
    publisher = Publisher(
        name="Elsevier",
        normalized_name="elsevier",
        registration_code="ELSEVIER",
        registration_support_status="SUPPORTED",
        registration_support_level="V0_1",
        registration_official_domains=["register.example"],
    )
    db_session.add_all([author, publisher])
    db_session.flush()
    registration_email = AuthorEmail(
        author_id=author.id,
        email="synthetic-worker-registration",
        normalized_email="synthetic-worker-registration",
        purpose="registration",
        verification_status="unverified",
        authorization_status="unconfirmed",
    )
    journal = Journal(
        publisher_id=publisher.id,
        name="Worker Journal",
        subject_categories=[],
        article_types=[],
    )
    db_session.add(journal)
    db_session.flush()
    portal = JournalSubmissionPortal(
        journal_id=journal.id,
        original_url="https://register.example/start",
        final_url="https://register.example/register",
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code="TEST_PLATFORM",
        confidence=1.0,
        evidence_summary=[],
        normalized_host="register.example",
        adapter_code="TEST_ADAPTER",
        adapter_name="Test Adapter",
        adapter_version="1.2.3",
        adapter_support_status="SUPPORTED",
        adapter_allowed_domains=["register.example"],
        adapter_last_verified_at=now,
        support_status="SUPPORTED",
    )
    grant = AuthorAuthorization(
        author_id=author.id,
        user_id=operator.id,
        permissions=["account:register"],
        valid_from=now - timedelta(minutes=1),
        valid_to=now + timedelta(hours=1),
    )
    db_session.add_all([portal, grant, registration_email])
    db_session.commit()
    return SimpleNamespace(
        author=author,
        publisher=publisher,
        journal=journal,
        support=publisher,
        portal=portal,
        grant=grant,
        registration_email=registration_email,
        user=operator,
    )


@pytest.fixture
def task(db_session, operator, registration_records):
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        platform_code="TEST_PLATFORM",
        idempotency_key="registration-worker-test",
    )
    return RegistrationService(db_session, operator, "worker-fixture").create_task(payload)


def refresh_task(db_session, task_id):
    db_session.expire_all()
    return db_session.get(RegistrationTask, task_id)


def test_default_worker_id_contains_process_identity():
    import os
    import socket

    assert default_worker_id() == f"{socket.gethostname()}:{os.getpid()}"


def test_only_one_worker_claims_registration_task(db_engine, db_session, task):
    first = RegistrationWorker(
        db_engine, worker_id="worker-1", executor=lambda task, db: None
    )
    second = RegistrationWorker(
        db_engine, worker_id="worker-2", executor=lambda task, db: None
    )

    assert first.claim_next() == task.id
    assert second.claim_next() is None

    claimed = refresh_task(db_session, task.id)
    assert claimed.task_status == "PROCESSING"
    assert claimed.worker_id == "worker-1"
    assert claimed.retry_count == 1
    assert claimed.last_heartbeat_at is not None
    assert claimed.lease_expires_at > utc_now()


def test_worker_persists_successful_execution(db_engine, db_session, task):
    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-success",
        executor=lambda task, db: RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={
                "current_step": "COMPLETED",
                "external_evidence_ref": "platform-registration-evidence",
            },
        ),
    )

    assert worker.run_once() is True

    completed = refresh_task(db_session, task.id)
    assert completed.task_status == "REGISTERED"
    assert completed.current_step == "COMPLETED"
    assert completed.completed_at is not None
    assert completed.worker_id is None
    assert completed.lease_expires_at is None
    assert completed.retryable is False


@pytest.mark.parametrize("actor_fixture", ["admin", "operator"])
def test_delegated_role_task_lifecycle_and_worker_revalidation(
    db_engine,
    db_session,
    request,
    actor_fixture,
    user_factory,
    registration_records,
):
    actor = request.getfixturevalue(actor_fixture)
    owner = user_factory(
        f"other-owner-{actor_fixture}", roles=("submission_operator",)
    )
    registration_records.grant.user_id = owner.id
    db_session.commit()
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        registration_email_id=registration_records.registration_email.id,
        confirm_registration_email=True,
        platform_code="TEST_PLATFORM",
        idempotency_key=f"delegated-role-{actor_fixture}",
    )
    service = RegistrationService(db_session, actor, "delegated-role")

    delegated = service.create_task(payload)
    assert delegated.created_by == actor.id
    assert delegated.authorization_id == registration_records.grant.id
    assert service.list_tasks()[1] == 1
    assert service.get_task(delegated.id).id == delegated.id
    service.cancel_task(delegated.id)
    assert service.retry_task(delegated.id).task_status == "PENDING"
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id=f"worker-{actor_fixture}",
        executor=lambda task, session: RegistrationExecutionResult(
            "REGISTERED", checkpoint={"external_evidence_ref": "delegated-evidence"}
        ),
    )
    assert worker.claim_next() == delegated.id
    worker.execute_claimed(delegated.id)
    completed = refresh_task(db_session, delegated.id)
    assert (completed.task_status, completed.error_code, completed.error_message) == (
        "REGISTERED",
        None,
        None,
    )


def test_expired_lease_can_be_reclaimed(db_engine, db_session, task):
    task.task_status = "PROCESSING"
    task.worker_id = "dead-worker"
    task.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    worker = RegistrationWorker(
        db_engine,
        worker_id="live-worker",
        executor=lambda task, db: RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={"external_evidence_ref": "platform-registration-evidence"},
        ),
    )

    assert worker.run_once() is True

    recovered = refresh_task(db_session, task.id)
    assert recovered.task_status == "REGISTERED"
    assert recovered.retry_count == 1


def test_lost_lease_cannot_overwrite_new_owner(db_engine, db_session, task):
    first = RegistrationWorker(
        db_engine,
        worker_id="worker-a",
        executor=lambda task, db: RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={"external_evidence_ref": "platform-registration-evidence"},
        ),
    )
    second = RegistrationWorker(
        db_engine,
        worker_id="worker-b",
        executor=lambda task, db: RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={"external_evidence_ref": "platform-registration-evidence"},
        ),
    )
    assert first.claim_next() == task.id
    task.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    assert second.claim_next() == task.id

    first.execute_claimed(task.id)

    owned_by_second = refresh_task(db_session, task.id)
    assert owned_by_second.task_status == "PROCESSING"
    assert owned_by_second.worker_id == "worker-b"


def test_stale_worker_cannot_write_checkpoint(db_engine, db_session, task):
    first = RegistrationWorker(db_engine, worker_id="worker-a")
    second = RegistrationWorker(db_engine, worker_id="worker-b")
    assert first.claim_next() == task.id
    task.lease_expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    assert second.claim_next() == task.id

    with pytest.raises(TaskLeaseLost):
        first.save_checkpoint(task.id, {"current_step": "STALE_WRITE"})

    owned_by_second = refresh_task(db_session, task.id)
    assert owned_by_second.current_step == "CLAIMED"
    assert owned_by_second.worker_id == "worker-b"


def test_cancellation_during_execution_wins_over_final_result(
    db_engine, db_session, task
):
    def cancel_before_result(claimed, session):
        db_session.get(RegistrationTask, task.id).cancel_requested = True
        db_session.commit()
        return RegistrationExecutionResult("REGISTERED")

    worker = RegistrationWorker(
        db_engine, worker_id="worker-cancel", executor=cancel_before_result
    )
    assert worker.claim_next() == task.id
    worker.execute_claimed(task.id)

    cancelled = refresh_task(db_session, task.id)
    assert cancelled.task_status == "CANCELLED"
    assert cancelled.worker_id is None
    assert cancelled.lease_expires_at is None


def test_authorization_revocation_during_execution_stops_at_checkpoint(
    db_engine, db_session, task, registration_records
):
    def revoke_before_result(claimed, session):
        registration_records.grant.revoked_at = utc_now()
        db_session.commit()
        return RegistrationExecutionResult("REGISTERED")

    worker = RegistrationWorker(
        db_engine, worker_id="worker-revoked", executor=revoke_before_result
    )
    assert worker.claim_next() == task.id
    worker.execute_claimed(task.id)

    failed = refresh_task(db_session, task.id)
    assert failed.task_status == "FAILED"
    assert failed.error_code == "PERMISSION_DENIED"
    assert failed.worker_id is None


def test_portal_disablement_during_execution_stops_at_checkpoint(
    db_engine, db_session, task, registration_records
):
    def disable_before_result(claimed, session):
        registration_records.portal.support_status = "DISABLED"
        db_session.commit()
        return RegistrationExecutionResult("REGISTERED")

    worker = RegistrationWorker(
        db_engine, worker_id="worker-disabled", executor=disable_before_result
    )
    assert worker.claim_next() == task.id
    worker.execute_claimed(task.id)

    failed = refresh_task(db_session, task.id)
    assert failed.task_status == "FAILED"
    assert failed.error_code == "JOURNAL_ENDPOINT_NOT_SUPPORTED"
    assert failed.worker_id is None


def test_retryable_failures_use_bounded_exponential_backoff(
    db_engine, db_session, task, monkeypatch
):
    monkeypatch.setattr(
        "app.workers.registration_worker.random.uniform", lambda low, high: 0
    )

    def fail(claimed, session):
        raise RegistrationExecutionError("temporary outage", retryable=True)

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-retry",
        executor=fail,
        retry_base_seconds=2,
        max_retry_delay_seconds=3,
    )

    assert worker.run_once() is True
    first_attempt = refresh_task(db_session, task.id)
    assert first_attempt.task_status == "PENDING"
    assert first_attempt.retryable is True
    assert first_attempt.available_at - first_attempt.last_heartbeat_at == timedelta(
        seconds=2
    )
    assert worker.run_once() is False

    first_attempt.available_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    assert worker.run_once() is True
    second_attempt = refresh_task(db_session, task.id)
    assert second_attempt.retry_count == 2
    assert second_attempt.available_at - second_attempt.last_heartbeat_at == timedelta(
        seconds=3
    )


def test_worker_retry_reuses_frozen_email_and_credential(
    db_engine, db_session, task, registration_records, monkeypatch
):
    monkeypatch.setattr(
        "app.workers.registration_worker.random.uniform", lambda low, high: 0
    )
    email = registration_records.registration_email
    registration_records.author.given_name = "Ada"
    registration_records.author.family_name = "Lovelace"
    email.verification_status = "verified"
    email.authorization_status = "authorized"
    db_session.commit()
    store = FakeCredentialStore()
    provider = RegistrationDataProvider(store=store)
    observed = []

    def execute(claimed, session):
        data = provider.load(claimed, session)
        observed.append((data.login_name, data.secret))
        if len(observed) == 1:
            email.normalized_email = "synthetic-worker-changed"
            email.email = "synthetic-worker-changed"
            db_session.commit()
            raise RegistrationExecutionError("temporary outage", retryable=True)
        return RegistrationExecutionResult(
            "REGISTERED", checkpoint={"external_evidence_ref": "snapshot-retry"}
        )

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-snapshot-retry",
        executor=execute,
        retry_base_seconds=2,
        max_retry_delay_seconds=3,
    )

    assert worker.run_once() is True
    pending = refresh_task(db_session, task.id)
    assert pending.task_status == "PENDING"
    pending.available_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    assert worker.run_once() is True

    assert [login_name for login_name, secret in observed] == [
        task.registration_email_snapshot,
        task.registration_email_snapshot,
    ]
    assert observed[0][1] == observed[1][1]
    assert observed[0][1] == store.get(f"registration:{task.id}")
    assert len(store.values) == 1
    assert refresh_task(db_session, task.id).task_status == "REGISTERED"


def test_retryable_error_after_submit_becomes_unknown_without_replay(
    db_engine, db_session, task
):
    worker = RegistrationWorker(db_engine, worker_id="worker-unknown")

    def fail_after_submit(claimed, session):
        worker.save_checkpoint(claimed.id, {"last_external_action": "SUBMIT"})
        raise RegistrationExecutionError("connection lost", retryable=True)

    worker.executor = fail_after_submit

    assert worker.run_once() is True

    unknown = refresh_task(db_session, task.id)
    assert unknown.task_status == "SUBMISSION_UNKNOWN"
    assert unknown.retryable is False
    assert unknown.available_at is None
    assert unknown.worker_id is None
    assert worker.run_once() is False


def test_non_retryable_execution_failure_is_terminal(db_engine, db_session, task):
    def fail(claimed, session):
        raise RegistrationExecutionError("invalid response", retryable=False)

    worker = RegistrationWorker(db_engine, worker_id="worker-failed", executor=fail)
    worker.run_once()

    failed = refresh_task(db_session, task.id)
    assert failed.task_status == "FAILED"
    assert failed.retryable is False
    assert failed.available_at is None
    assert failed.completed_at is not None


def test_default_executor_only_admits_then_requests_manual_review(
    db_engine, db_session, task
):
    worker = RegistrationWorker(db_engine, worker_id="worker-default")

    assert worker.run_once() is True

    review = refresh_task(db_session, task.id)
    assert review.task_status == "NEEDS_MANUAL_REVIEW"
    assert review.current_step == "HANDOFF_MANUAL_REVIEW"
    assert review.error_code is None
    assert review.worker_id is None


@pytest.mark.parametrize("status", ["SUBMITTING", "SUBMISSION_UNKNOWN"])
def test_external_submission_states_are_never_resubmitted(
    db_engine, db_session, task, status
):
    task.task_status = status
    db_session.commit()
    executed = False

    def execute(claimed, session):
        nonlocal executed
        executed = True
        return RegistrationExecutionResult("REGISTERED")

    worker = RegistrationWorker(db_engine, worker_id="worker-safe", executor=execute)

    assert worker.run_once() is False
    assert executed is False
    assert refresh_task(db_session, task.id).task_status == status


def test_recovered_task_with_submission_action_is_not_executed(
    db_engine, db_session, task
):
    task.task_status = "PROCESSING"
    task.worker_id = "dead-worker"
    task.lease_expires_at = utc_now() - timedelta(seconds=1)
    task.last_external_action = "SUBMIT"
    db_session.commit()
    executed = False

    def execute(claimed, session):
        nonlocal executed
        executed = True
        return RegistrationExecutionResult("REGISTERED")

    worker = RegistrationWorker(db_engine, worker_id="worker-safe", executor=execute)

    assert worker.run_once() is False
    assert executed is False
    recovered = refresh_task(db_session, task.id)
    assert recovered.task_status == "SUBMISSION_UNKNOWN"
    assert recovered.worker_id is None
    assert recovered.lease_expires_at is None
    assert recovered.retryable is False


def test_executor_saves_steps_and_never_replays_unknown_result(db_session, task):
    checkpoints = []

    class FakeProvider:
        def load(self, claimed, session):
            return RegistrationData(
                task_id=claimed.id,
                login_name="synthetic-login",
                secret="classified-secret",
                profile={"given_name": "Ada", "family_name": "Lovelace"},
                portal_url="https://register.example/start",
                allowed_hosts=("register.example",),
                adapter_code="TEST_ADAPTER",
                adapter_version="1.2.3",
            )

    class UnknownAdapter:
        def execute(self, data, browser, checkpoint):
            return RegistrationReceipt(
                "NEEDS_MANUAL_REVIEW",
                {"current_step": "SUBMISSION_UNKNOWN"},
            )

    class UnknownRegistry:
        def __init__(self):
            self.submit_calls = 0

        def get(self, code, version):
            self.submit_calls += 1
            return UnknownAdapter()

    registry = UnknownRegistry()

    class AllowPreflight:
        def evaluate(self, portal):
            return registry.get(portal.adapter_code, portal.adapter_version)

    class FakeBrowser:
        def close(self):
            pass

    executor = RegistrationAutomationExecutor(
        preflight=AllowPreflight(),
        provider=FakeProvider(),
        adapters=registry,
        browser_factory=lambda **kwargs: FakeBrowser(),
    )
    result = executor.execute(task, db_session, checkpoints.append)

    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert result.checkpoint["current_step"] == "SUBMISSION_UNKNOWN"
    assert registry.submit_calls == 1
    assert "secret" not in result.checkpoint
    assert "classified-secret" not in str(result.checkpoint)


def test_worker_executes_real_browser_adapter_without_external_network(db_engine, db_session, task):
    from playwright.sync_api import sync_playwright
    from app.automation.registration_adapters import LabelFormRegistrationAdapter
    from app.automation.registration_browser import VisibleRegistrationBrowser
    from app.automation.registration_executor import RegistrationAutomationExecutor

    html = '''<!doctype html><form>
    <label>First Name <input name="first" /></label>
    <label>Last Name <input name="last" /></label>
    <label>Email <input name="email" /></label>
    <label>Password <input name="password" type="password" /></label>
    <label>Confirm Password <input name="confirm" type="password" /></label>
    <button type="submit">Register</button></form>
    <script>document.querySelector('form').addEventListener('submit', (event) => {
      event.preventDefault();
      const receipt = document.createElement('div');
      receipt.dataset.accountId = 'worker-account-1';
      document.body.appendChild(receipt);
    });</script>'''
    manager = sync_playwright().start()
    chrome = manager.chromium.launch(headless=True, channel="chrome")
    page = chrome.new_page()
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.route("https://register.example/**", lambda route: route.fulfill(
        status=200, content_type="text/html", body=html
    ))
    browser = VisibleRegistrationBrowser(allowed_hosts=("register.example",), headless=True)
    browser._playwright = manager
    browser._browser = chrome
    browser._page = page
    adapter = LabelFormRegistrationAdapter()

    class Provider:
        def load(self, claimed, session):
            return RegistrationData(
                task_id=claimed.id,
                login_name="synthetic-login",
                secret="synthetic-password",
                profile={"given_name": "Ada", "family_name": "Lovelace"},
                portal_url="https://register.example/start",
                allowed_hosts=("register.example",),
                adapter_code="TEST_ADAPTER",
                adapter_version="1.2.3",
            )

    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: adapter),
        provider=Provider(),
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: browser,
    )
    worker = RegistrationWorker(db_engine, worker_id="worker-browser-integration")
    observed = {}

    def record_checkpoint(checkpoint):
        if checkpoint["current_step"] == "SUBMITTING_REGISTRATION":
            observed["first"] = page.locator('input[name="first"]').input_value()
            observed["last"] = page.locator('input[name="last"]').input_value()
        worker.save_checkpoint(task.id, checkpoint)

    worker.executor = lambda claimed, session: executor.execute(
        claimed, session, record_checkpoint
    )

    try:
        assert worker.run_once() is True
        completed = refresh_task(db_session, task.id)
        assert completed.task_status == "REGISTERED", (
            completed.current_step,
            completed.error_code,
            completed.error_message,
        )
        assert completed.current_step == "COMPLETED"
        assert completed.last_external_action == "SUBMITTING"
        assert completed.external_evidence_ref == "worker-account-1"
        assert observed == {"first": "Ada", "last": "Lovelace"}
        assert requests
        assert all(url.startswith("https://register.example/") for url in requests)
    finally:
        if browser._page is not None:
            browser.close()


def test_unknown_final_action_is_persisted_and_never_reclaimed(db_engine, db_session, task):
    class UnknownBrowser:
        def __init__(self):
            self.stage = ""
            self.intervene_on = None
            self.clicks = 0
            self.closed = False

        def open(self, url):
            pass

        def fill(self, labels, value):
            pass

        def click(self, labels):
            self.clicks += 1

        def intervene(self, kind, checkpoint):
            return {"current_step": f"HANDOFF_{kind}", "browser_handoff_id": str(uuid4()), **checkpoint}

        def registration_account_id(self):
            return None

        def close(self):
            self.closed = True

    from app.automation.registration_adapters import LabelFormRegistrationAdapter
    from app.automation.registration_executor import RegistrationAutomationExecutor

    browser = UnknownBrowser()
    adapter = LabelFormRegistrationAdapter()
    provider = SimpleNamespace(load=lambda claimed, session: RegistrationData(
        task_id=claimed.id,
        login_name="synthetic-login",
        secret="synthetic-password",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="TEST_ADAPTER",
        adapter_version="1.2.3",
    ))
    executor = RegistrationAutomationExecutor(
        preflight=SimpleNamespace(evaluate=lambda portal: adapter),
        provider=provider,
        adapters=SimpleNamespace(),
        browser_factory=lambda **kwargs: browser,
    )
    worker = RegistrationWorker(db_engine, worker_id="worker-unknown-action")
    worker.executor = lambda claimed, session: executor.execute(
        claimed, session, lambda checkpoint: worker.save_checkpoint(claimed.id, checkpoint)
    )

    assert worker.run_once() is True
    completed = refresh_task(db_session, task.id)
    assert completed.task_status == "NEEDS_MANUAL_REVIEW"
    assert completed.current_step == "HANDOFF_SUBMISSION_UNKNOWN"
    assert completed.last_external_action == "SUBMISSION_UNKNOWN"
    assert browser.clicks == 1

    second = RegistrationWorker(
        db_engine,
        worker_id="worker-must-not-replay",
        executor=lambda claimed, session: pytest.fail("unknown final action was replayed"),
    )
    assert second.run_once() is False
    assert browser.clicks == 1

def test_robots_preflight_reaches_handoff_api_without_browser(
    client, operator_context, db_engine, db_session, task
):
    from app.automation.registration_adapters import LabelFormRegistrationAdapter
    from app.automation.registration_executor import RegistrationAutomationExecutor
    from app.automation.registration_preflight import RegistrationAdapterRegistry, RegistrationPreflight

    class RejectRobots:
        def assert_allowed(self, url):
            from app.crawlers.url_security import UrlSecurityError
            raise UrlSecurityError("robots 规则禁止访问该路径")

    registry = RegistrationAdapterRegistry()
    registry.register("TEST_ADAPTER", "1.2.3", LabelFormRegistrationAdapter())
    provider = SimpleNamespace(load=lambda claimed, session: RegistrationData(
        task_id=claimed.id,
        login_name="synthetic-login",
        secret="synthetic-password",
        profile={"given_name": "Ada", "family_name": "Lovelace"},
        portal_url="https://register.example/start",
        allowed_hosts=("register.example",),
        adapter_code="TEST_ADAPTER",
        adapter_version="1.2.3",
    ))
    executor = RegistrationAutomationExecutor(
        preflight=RegistrationPreflight(adapters=registry, url_checker=RejectRobots()),
        provider=provider,
        adapters=registry,
        browser_factory=lambda **kwargs: pytest.fail("robots rejection opened a browser"),
    )
    worker = RegistrationWorker(db_engine, worker_id="worker-robots-handoff")
    worker.executor = lambda claimed, session: executor.execute(
        claimed, session, lambda checkpoint: worker.save_checkpoint(claimed.id, checkpoint)
    )

    assert worker.run_once() is True
    response = client.get(f"/api/v1/registration/tasks/{task.id}/handoff")

    assert response.status_code == 200, response.text
    assert response.json()["manual_url"] == "https://register.example/register"
    assert response.json()["current_step"] == "HANDOFF_ROBOTS"
    assert response.json()["browser_handoff_id"]
    assert response.json()["resumable"] is False


def test_worker_accepts_generic_portal_prerequisites(
    db_session, operator, registration_records, task
):
    publisher = registration_records.publisher
    publisher.registration_code = None
    publisher.registration_support_status = None
    publisher.registration_support_level = None
    portal = registration_records.portal
    portal.verification_status = "UNVERIFIED"
    portal.access_status = "USER_PROVIDED"
    portal.adapter_code = None
    portal.adapter_name = None
    portal.adapter_version = None
    portal.adapter_support_status = None
    portal.support_status = "TESTING"
    portal.entry_source = "USER_PROVIDED"
    portal.automation_mode = "GENERIC_AI"
    portal.trust_domain_set = ["example.com", "register.example"]
    db_session.commit()

    worker = RegistrationWorker(db_session.bind, worker_id="worker-generic")

    worker._validate_prerequisites(task, db_session)


def test_worker_opens_external_browser_for_robots_handoff(
    db_engine, db_session, task, monkeypatch
):
    opened = []
    monkeypatch.setattr(
        "app.workers.registration_worker.webbrowser.open",
        lambda url: opened.append(url),
    )
    receipt = registration_handoff(
        "HANDOFF_ROBOTS", "https://www.example.com/journal"
    )
    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-robots",
        executor=lambda claimed, session: RegistrationExecutionResult(
            receipt.status, receipt.checkpoint
        ),
    )

    assert worker.run_once() is True
    assert opened == ["https://www.example.com/journal"]


def test_manual_browser_marks_review_task_registered(db_engine, db_session, task):
    from app.automation.manual_browser import mark_task_registered

    task.task_status = "NEEDS_MANUAL_REVIEW"
    task.current_step = "HANDOFF_ADAPTER_NOT_REGISTERED"
    db_session.commit()

    assert mark_task_registered(
        db_engine,
        task.id,
        "existing-account:example",
        already_registered=True,
    ) is True

    completed = refresh_task(db_session, task.id)
    assert completed.task_status == "REGISTERED"
    assert completed.current_step == "ALREADY_REGISTERED"
    assert completed.external_evidence_ref == "existing-account:example"
    assert completed.completed_at is not None
    assert completed.retryable is False
    assert completed.worker_id is None
    assert completed.lease_expires_at is None


def test_manual_browser_does_not_mark_cancelled_task_registered(
    db_engine, db_session, task
):
    from app.automation.manual_browser import mark_task_registered

    task.task_status = "CANCELLED"
    task.current_step = "用户取消"
    db_session.commit()

    assert mark_task_registered(
        db_engine, task.id, "existing-account:example"
    ) is False
    assert refresh_task(db_session, task.id).task_status == "CANCELLED"


def test_worker_persists_bounded_automation_checkpoint(db_engine, db_session, task):
    worker = RegistrationWorker(db_engine, worker_id="worker-checkpoint")
    assert worker.claim_next() == task.id

    worker.save_checkpoint(
        task.id,
        {
            "current_step": "SUBMITTING_REGISTRATION",
            "last_external_action": "SUBMITTING",
            "phase": "SUBMITTED",
            "submitted_at": "2026-12-06T03:00:00+00:00",
            "email_verified": False,
            "processed_message_hashes": ["hash-1"],
            "password": "classified-secret",
        },
    )

    stored = refresh_task(db_session, task.id)
    assert stored.automation_checkpoint["phase"] == "SUBMITTED"
    assert stored.automation_checkpoint["processed_message_hashes"] == ["hash-1"]
    assert "classified-secret" not in str(stored.automation_checkpoint)
    assert stored.current_step == "SUBMITTING_REGISTRATION"
    assert stored.last_external_action == "SUBMITTING"


def test_worker_reclaims_explicitly_resumed_submitted_task(db_engine, db_session, task):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
        "email_verified": False,
    }
    db_session.commit()
    executed = []

    def execute(claimed, session):
        executed.append(claimed.id)
        return RegistrationExecutionResult(
            "REGISTERED",
            checkpoint={"external_evidence_ref": "resumed-account"},
        )

    worker = RegistrationWorker(
        db_engine, worker_id="worker-resumed", executor=execute
    )

    assert worker.run_once() is True
    assert executed == [task.id]
    completed = refresh_task(db_session, task.id)
    assert completed.task_status == "REGISTERED"
    assert completed.last_external_action == "SUBMITTING"


def test_worker_never_reclaims_submission_unknown(db_engine, db_session, task):
    task.task_status = "SUBMISSION_UNKNOWN"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMISSION_UNKNOWN"
    task.browser_handoff_id = "handoff-1"
    db_session.commit()
    executed = []

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-unknown",
        executor=lambda claimed, session: executed.append(claimed.id),
    )

    assert worker.run_once() is False
    assert executed == []
    assert refresh_task(db_session, task.id).task_status == "SUBMISSION_UNKNOWN"


def test_worker_does_not_reclaim_submitted_task_without_handoff(
    db_engine, db_session, task
):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = None
    task.automation_checkpoint = {
        "schema_version": 1,
        "phase": "SUBMITTED",
        "submitted_at": "2026-12-06T03:00:00+00:00",
    }
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-no-handoff",
        executor=lambda claimed, session: pytest.fail("must not execute"),
    )

    assert worker.run_once() is False


def test_claimed_submission_with_incomplete_checkpoint_becomes_unknown(
    db_engine, db_session, task
):
    task.task_status = "PENDING"
    task.current_step = "RESUMING"
    task.last_external_action = "SUBMITTING"
    task.browser_handoff_id = "handoff-1"
    task.automation_checkpoint = {"schema_version": 1, "phase": "FORM"}
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id="worker-incomplete",
        executor=lambda claimed, session: pytest.fail("must not execute"),
    )

    assert worker.claim_next() == task.id
    worker.execute_claimed(task.id)

    recovered = refresh_task(db_session, task.id)
    assert recovered.task_status == "SUBMISSION_UNKNOWN"
    assert recovered.worker_id is None
    assert recovered.retryable is False
