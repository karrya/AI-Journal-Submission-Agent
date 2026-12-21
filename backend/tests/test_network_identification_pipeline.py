from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.models import (
    DiscoveryTask,
    Journal,
    JournalDiscoveryLog,
    JournalSourceSnapshot,
    JournalSubmissionPortal,
)
from app.crawlers.url_security import FetchResult
from app.schemas.identification import IdentifyRequest
from app.services.discovery_providers import CandidateSeed, ProviderError
from app.services.identification import JournalIdentificationService
from app.services.network_identification import NetworkIdentificationService
from app.workers.discovery_worker import DiscoveryWorker
from sqlalchemy import select, update


def html_response(url, html):
    return FetchResult(
        final_url=url,
        status=200,
        headers={"content-type": "text/html; charset=utf-8"},
        body=html.encode(),
        text=html,
        redirects=(),
        content_sha256="hash-" + url,
    )


PORTAL_URL = "https://www.editorialmanager.com/network"
PORTAL_LINK = f"<a href='{PORTAL_URL}'>Submit Your Manuscript</a>"
PORTAL_PAGE = html_response(
    PORTAL_URL,
    "<title>Editorial Manager</title><form><input type='password'></form>",
)


class FakeProvider:
    def __init__(self, seeds=None, error=None):
        self.seeds = seeds or []
        self.error = error

    def discover(self, journal_name, issn, eissn):
        if self.error:
            raise self.error
        return self.seeds


class FakeWebsite:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        return self.pages[url]


class QueueBrowser:
    def __init__(self, responses, wait_hook=None):
        self.responses = responses
        self.wait_hook = wait_hook
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        if kwargs.get("interactive") and self.wait_hook:
            self.wait_hook(kwargs["wait_callback"])
        return response


def discovery_settings(service, *, interactive=False):
    service.settings = SimpleNamespace(
        storage_root=service.settings.storage_root,
        discovery_interactive_browser=interactive,
    )
    return service


def create_task(db_session, admin, name="Network Journal"):
    response = JournalIdentificationService(db_session, admin, "network-pipeline").create_network_task(
        IdentifyRequest(
            publisher_name="Publisher",
            journal_name=name,
            issn="0378-5955",
        )
    )
    return db_session.get(DiscoveryTask, str(response.task_id))


def test_pipeline_persists_verified_identity_portal_and_evidence(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    pages = {
        "https://journal.example": html_response(
            "https://journal.example",
            """<title>Network Journal</title><body>ISSN 0378-5955
            <a href='/guide'>Guide for Authors</a>
            <a href='https://www.editorialmanager.com/network'>Submit Your Manuscript</a>
            </body>""",
        ),
        "https://journal.example/guide": html_response(
            "https://journal.example/guide",
            "<title>Guide for Authors</title><body>Network Journal instructions</body>",
        ),
        "https://www.editorialmanager.com/network": html_response(
            "https://www.editorialmanager.com/network",
            "<title>Editorial Manager</title><form><input type='password'></form>",
        ),
    }
    task = create_task(db_session, admin)
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
    ).execute(task)

    assert result.journal_id is not None
    journal = db_session.get(Journal, result.journal_id)
    assert journal.identity_status == "VERIFIED"
    assert journal.name == "Network Journal"
    assert journal.author_guidelines_url == "https://journal.example/guide"
    assert journal.submission_url == "https://www.editorialmanager.com/network"
    assert journal.verified_at is not None
    portal = db_session.scalar(select(JournalSubmissionPortal).where(
        JournalSubmissionPortal.journal_id == journal.id
    ))
    assert portal.platform_code == "EDITORIAL_MANAGER"
    assert portal.verification_status == "VERIFIED"
    assert portal.access_status == "LOGIN_REQUIRED"
    snapshots = db_session.scalars(select(JournalSourceSnapshot).where(
        JournalSourceSnapshot.task_id == task.id
    )).all()
    assert len(snapshots) == 3
    assert all(snapshot.journal_id == journal.id for snapshot in snapshots)
    assert all(snapshot.storage_path for snapshot in snapshots)
    logs = db_session.scalars(select(JournalDiscoveryLog).where(
        JournalDiscoveryLog.task_id == task.id
    )).all()
    assert logs
    candidates = result.checkpoint["response"]["candidates"]
    assert candidates[0]["identity_status"] == "VERIFIED"
    assert candidates[0]["platform_code"] == "EDITORIAL_MANAGER"
    assert candidates[0]["evidence"]


def test_missing_submission_portal_requires_confirmation_without_creating_journal(
    db_session, admin
):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    pages = {
        "https://journal.example": html_response(
            "https://journal.example",
            "<title>Network Journal</title><body>ISSN 0378-5955</body>",
        ),
    }
    task = create_task(db_session, admin)
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
    ).execute(task)

    assert result.journal_id is None
    candidate = result.checkpoint["response"]["candidates"][0]
    assert candidate["identity_status"] == "NEEDS_CONFIRMATION"
    assert "投稿注册入口" in candidate["conflict_reason"]
    assert db_session.query(Journal).count() == 0
    assert db_session.query(JournalSubmissionPortal).count() == 0


def test_multiple_verified_candidates_require_selection_without_creating_journal(db_session, admin):
    seeds = [
        CandidateSeed("Network Journal", "Publisher", "03785955", None, "https://one.example", ("OPENALEX",)),
        CandidateSeed("Network Journal", "Publisher", "03785955", None, "https://two.example", ("CROSSREF",)),
    ]
    pages = {
        "https://one.example": html_response("https://one.example", "<title>Network Journal</title>0378-5955"),
        "https://two.example": html_response("https://two.example", "<title>Network Journal</title>0378-5955"),
    }
    task = create_task(db_session, admin)
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider(seeds)],
        http_client=FakeWebsite(pages),
    ).execute(task)
    assert result.journal_id is None
    assert db_session.query(Journal).count() == 0
    statuses = [item["identity_status"] for item in result.checkpoint["response"]["candidates"]]
    assert statuses == ["NEEDS_CONFIRMATION", "NEEDS_CONFIRMATION"]


def test_portal_access_status_distinguishes_public_and_captcha(db_session, admin):
    seeds = [
        CandidateSeed("Network Journal", "Publisher", "03785955", None, "https://one.example", ("OPENALEX",)),
        CandidateSeed("Network Journal", "Publisher", "03785955", None, "https://two.example", ("CROSSREF",)),
    ]
    pages = {
        "https://one.example": html_response(
            "https://one.example",
            "<title>Network Journal</title>0378-5955<a href='https://one.example/submit'>Submit Your Manuscript</a>",
        ),
        "https://two.example": html_response(
            "https://two.example",
            "<title>Network Journal</title>0378-5955<a href='https://two.example/submit'>Submit Your Manuscript</a>",
        ),
        "https://one.example/submit": html_response("https://one.example/submit", "<title>Public portal</title>"),
        "https://two.example/submit": html_response("https://two.example/submit", "<title>Blocked</title>CAPTCHA verify you are human"),
    }
    task = create_task(db_session, admin)
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider(seeds)],
        http_client=FakeWebsite(pages),
        browser_client=QueueBrowser([pages["https://two.example/submit"]]),
    ).execute(task)
    candidates = result.checkpoint["response"]["candidates"]
    assert candidates[0]["portal_access_status"] == "PUBLIC_ACCESS"
    assert candidates[1]["portal_access_status"] == "BLOCKED"
    assert candidates[1]["portal_verification_status"] == "NEEDS_REVIEW"


def test_name_only_search_result_is_not_automatically_verified(db_session, admin):
    response = JournalIdentificationService(db_session, admin, "name-only").create_network_task(
        IdentifyRequest(publisher_name="Publisher", journal_name="Generic Journal")
    )
    task = db_session.get(DiscoveryTask, str(response.task_id))
    seed = CandidateSeed(
        "Generic Journal", "Publisher", None, None,
        "https://lookalike.example", ("KIMI",),
    )
    pages = {
        "https://lookalike.example": html_response(
            "https://lookalike.example", "<title>Generic Journal</title>Advertising page"
        )
    }
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
    ).execute(task)
    assert result.journal_id is None
    assert result.checkpoint["response"]["candidates"][0]["identity_status"] == "NEEDS_CONFIRMATION"


def test_temporary_homepage_http_failure_uses_worker_retry(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    pages = {
        "https://journal.example": replace(
            html_response("https://journal.example", "unavailable"), status=503
        )
    }
    task = create_task(db_session, admin)
    service = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
    )
    with pytest.raises(ProviderError) as caught:
        service.execute(task)
    assert caught.value.retryable is True


def test_identifier_name_conflict_does_not_overwrite_existing_journal(db_session, admin):
    existing = JournalIdentificationService(db_session, admin, "existing-journal").create_journal(
        publisher_name="Publisher", name="Existing Journal", issn="03785955", aliases=[]
    )
    seed = CandidateSeed(
        "Different Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    pages = {
        "https://journal.example": html_response(
            "https://journal.example", "<title>Different Journal</title>0378-5955"
        )
    }
    task = create_task(db_session, admin, name="Different Journal")
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
    ).execute(task)
    assert result.journal_id is None
    db_session.expire_all()
    assert existing.identity_status == "UNVERIFIED"
    assert db_session.query(Journal).count() == 1
    assert result.checkpoint["response"]["candidates"][0]["identity_status"] == "CONFLICT"


def test_javascript_page_uses_isolated_browser_fallback(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    home = f"""<title>Network Journal</title><body>ISSN 0378-5955
        <a href='/guide'>Guide for Authors</a>{PORTAL_LINK}</body>"""
    pages = {
        "https://journal.example": html_response(
            "https://journal.example", "<html><body>Please enable JavaScript</body></html>"
        ),
        "https://journal.example/guide": html_response(
            "https://journal.example/guide", "<title>Guide</title>Network Journal"
        ),
        PORTAL_URL: PORTAL_PAGE,
    }
    class Browser:
        def __init__(self):
            self.calls = []
        def get(self, url, **kwargs):
            self.calls.append(url)
            return html_response(url, home)

    browser = Browser()
    task = create_task(db_session, admin)
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite(pages),
        browser_client=browser,
    ).execute(task)
    assert browser.calls == ["https://journal.example"]
    assert result.journal_id is not None


def test_spa_shell_page_uses_browser_fallback_and_discovers_portal(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    shell = html_response(
        "https://journal.example",
        "<html><head><title>hk</title></head><body>"
        "<noscript>You need to enable JavaScript to run this app.</noscript>"
        "<div id='root'></div></body></html>",
    )
    rendered = html_response(
        "https://journal.example",
        f"<title>Network Journal</title><body>ISSN 0378-5955{PORTAL_LINK}</body>",
    )
    task = create_task(db_session, admin)

    class Browser:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return rendered

    browser = Browser()
    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({
            "https://journal.example": shell,
            PORTAL_URL: PORTAL_PAGE,
        }),
        browser_client=browser,
    ).execute(task)

    assert browser.calls == [("https://journal.example", {"interactive": False})]
    assert result.journal_id is not None
    candidate = result.checkpoint["response"]["candidates"][0]
    assert candidate["submission_url"] == PORTAL_URL


def test_pipeline_retries_when_all_discovery_paths_fail_temporarily(db_session, admin):
    task = create_task(db_session, admin)
    service = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider(error=ProviderError("outage", retryable=True))],
        http_client=FakeWebsite({}),
    )
    with pytest.raises(ProviderError) as caught:
        service.execute(task)
    assert caught.value.retryable is True


def test_service_shares_configured_http_policy_with_browser(db_session, monkeypatch):
    settings = SimpleNamespace(
        environment="test",
        storage_root="/tmp/discovery-test",
        discovery_respect_robots=False,
        discovery_interactive_browser=True,
        discovery_challenge_timeout_seconds=600,
        discovery_challenge_poll_seconds=2.0,
    )
    monkeypatch.setattr(
        "app.services.network_identification.get_settings",
        lambda: settings,
    )

    service = NetworkIdentificationService(db_session, providers=[])

    assert service.http_client.respect_robots is False
    assert service.browser_client.http_client is service.http_client
    assert service.browser_client.interactive is True
    assert service.browser_client.challenge_timeout_seconds == 600
    service.http_client.close()


def test_http_403_uses_one_browser_fallback_and_persists_real_content(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    forbidden = replace(
        html_response("https://journal.example", "Forbidden"),
        status=403,
    )
    real = html_response(
        "https://journal.example",
        f"<title>Network Journal</title><body>ISSN 0378-5955{PORTAL_LINK}</body>",
    )
    browser = QueueBrowser([real])
    task = create_task(db_session, admin)

    result = NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({
            "https://journal.example": forbidden,
            PORTAL_URL: PORTAL_PAGE,
        }),
        browser_client=browser,
    ).execute(task)

    assert result.journal_id is not None
    assert browser.calls == [("https://journal.example", {"interactive": False})]


def test_unresolved_captcha_creates_no_snapshot_or_official_evidence(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    challenge = html_response(
        "https://journal.example",
        "<title>Are you a robot?</title><body>CAPTCHA</body>",
    )
    browser = QueueBrowser([challenge])
    task = create_task(db_session, admin)
    service = discovery_settings(NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({"https://journal.example": challenge}),
        browser_client=browser,
    ))

    result = service.execute(task)

    candidate = result.checkpoint["response"]["candidates"][0]
    assert result.journal_id is None
    assert candidate["sources"] == ["OPENALEX"]
    assert candidate["evidence"] == []
    assert "人机验证" in candidate["conflict_reason"]
    assert db_session.scalars(select(JournalSourceSnapshot).where(
        JournalSourceSnapshot.task_id == task.id
    )).all() == []


def test_interactive_captcha_renews_lease_and_saves_only_real_page(db_session, admin):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    challenge = replace(
        html_response("https://journal.example", "Are you a robot? CAPTCHA"),
        status=403,
    )
    real = html_response(
        "https://journal.example",
        f"<title>Network Journal</title><body>ISSN 0378-5955{PORTAL_LINK}</body>",
    )
    task = create_task(db_session, admin)
    wait_observations = []

    def observe_wait(callback):
        previous_lease = task.lease_expires_at
        callback(0)
        wait_observations.append((task.stage, task.lease_expires_at > previous_lease))

    browser = QueueBrowser([challenge, real], wait_hook=observe_wait)
    service = discovery_settings(NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({
            "https://journal.example": challenge,
            PORTAL_URL: PORTAL_PAGE,
        }),
        browser_client=browser,
    ), interactive=True)

    result = service.execute(task)

    assert result.journal_id is not None
    assert browser.calls[0][1] == {"interactive": False}
    assert browser.calls[1][1]["interactive"] is True
    assert wait_observations == [("WAITING_HUMAN", True)]
    snapshots = db_session.scalars(select(JournalSourceSnapshot).where(
        JournalSourceSnapshot.task_id == task.id
    )).all()
    assert len(snapshots) == 2
    assert snapshots[0].text_excerpt.startswith("Network Journal ISSN 0378-5955")
    assert "CAPTCHA" not in snapshots[0].text_excerpt


def test_http_cloudflare_challenge_opens_single_interactive_browser_at_original_url(
    db_session, admin
):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    challenge = replace(
        html_response(
            "https://journal.example?__cf_chl_rt_tk=stale",
            "<html><head><title>请稍候…</title></head>"
            "<body>正在进行安全验证 验证您不是自动程序</body></html>",
        ),
        status=403,
    )
    real = html_response(
        "https://journal.example",
        f"<title>Network Journal</title><body>ISSN 0378-5955{PORTAL_LINK}</body>",
    )
    task = create_task(db_session, admin)
    wait_observations = []

    def observe_wait(callback):
        previous_lease = task.lease_expires_at
        callback(0)
        wait_observations.append((task.stage, task.lease_expires_at > previous_lease))

    browser = QueueBrowser([real], wait_hook=observe_wait)
    service = discovery_settings(NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({
            "https://journal.example": challenge,
            PORTAL_URL: PORTAL_PAGE,
        }),
        browser_client=browser,
    ), interactive=True)

    result = service.execute(task)

    assert result.journal_id is not None
    assert len(browser.calls) == 1
    assert browser.calls[0][0] == "https://journal.example"
    assert browser.calls[0][1]["interactive"] is True
    assert wait_observations == [("WAITING_HUMAN", True)]
    snapshots = db_session.scalars(select(JournalSourceSnapshot).where(
        JournalSourceSnapshot.task_id == task.id
    )).all()
    assert len(snapshots) == 2
    assert any(
        snapshot.original_url == "https://journal.example"
        and snapshot.text_excerpt.startswith("Network Journal ISSN 0378-5955")
        for snapshot in snapshots
    )
    assert any(snapshot.original_url == PORTAL_URL for snapshot in snapshots)


def test_browser_detected_cloudflare_challenge_reopens_interactive_at_original_url(
    db_session, admin
):
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    forbidden = replace(
        html_response("https://journal.example", "Forbidden"),
        status=403,
    )
    headless_challenge = replace(
        html_response(
            "https://journal.example?__cf_chl_rt_tk=stale",
            "<html><head><title>Just a moment...</title></head>"
            "<script src='https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x'>"
            "</script></html>",
        ),
        status=403,
    )
    real = html_response(
        "https://journal.example",
        f"<title>Network Journal</title><body>ISSN 0378-5955{PORTAL_LINK}</body>",
    )
    task = create_task(db_session, admin)
    browser = QueueBrowser([headless_challenge, real])
    service = discovery_settings(NetworkIdentificationService(
        db_session,
        providers=[FakeProvider([seed])],
        http_client=FakeWebsite({
            "https://journal.example": forbidden,
            PORTAL_URL: PORTAL_PAGE,
        }),
        browser_client=browser,
    ), interactive=True)

    result = service.execute(task)

    assert result.journal_id is not None
    assert browser.calls[0][0] == "https://journal.example"
    assert browser.calls[0][1] == {"interactive": False}
    assert browser.calls[1][0] == "https://journal.example"
    assert browser.calls[1][1]["interactive"] is True


@pytest.mark.parametrize("interference", ["cancel", "lose_lease"])
def test_worker_observes_cancellation_and_lease_loss_during_human_wait(
    db_engine, db_session, admin, interference
):
    task = create_task(db_session, admin)
    seed = CandidateSeed(
        "Network Journal", "Publisher", "03785955", None,
        "https://journal.example", ("OPENALEX",),
    )
    challenge = replace(
        html_response("https://journal.example", "Are you a robot? CAPTCHA"),
        status=403,
    )

    def interfere(callback):
        values = (
            {"cancel_requested": True}
            if interference == "cancel"
            else {"worker_id": "replacement-worker"}
        )
        db_session.execute(
            update(DiscoveryTask).where(DiscoveryTask.id == task.id).values(**values)
        )
        db_session.commit()
        callback(0)

    browser = QueueBrowser([challenge, challenge], wait_hook=interfere)

    def execute(claimed_task, session):
        service = discovery_settings(NetworkIdentificationService(
            session,
            worker_id="human-wait-worker",
            providers=[FakeProvider([seed])],
            http_client=FakeWebsite({"https://journal.example": challenge}),
            browser_client=browser,
        ), interactive=True)
        return service.execute(claimed_task)

    worker = DiscoveryWorker(
        db_engine,
        worker_id="human-wait-worker",
        executor=execute,
    )
    assert str(worker.claim_next()) == task.id
    worker.execute_claimed(task.id)

    db_session.expire_all()
    task = db_session.get(DiscoveryTask, task.id)
    if interference == "cancel":
        assert task.status == "CANCELLED"
        assert task.worker_id is None
    else:
        assert task.status == "PROCESSING"
        assert task.worker_id == "replacement-worker"
    assert db_session.scalars(select(JournalSourceSnapshot).where(
        JournalSourceSnapshot.task_id == task.id
    )).all() == []
