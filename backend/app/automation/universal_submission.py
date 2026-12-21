"""Universal AI implementation of the existing submission adapter protocol."""

from __future__ import annotations

from dataclasses import replace

from app.automation.submission_agent import SubmissionAgent
from app.automation.submission_handoff import SubmissionHandoffRequested


class UniversalSubmissionAdapter:
    def __init__(
        self,
        browser,
        model,
        *,
        agent_factory=SubmissionAgent,
        max_steps=80,
        timeout_seconds=900,
        handoff_manager=None,
    ):
        self.browser = browser
        self.model = model
        self.agent_factory = agent_factory
        self.max_steps = max_steps
        self.timeout_seconds = timeout_seconds
        self.handoff_manager = handoff_manager
        self.allowed_hosts = ()
        self.resume_session_state = None
        self._detached = False
        self.handoff_id = None
        self.last_agent = None

    def _agent(self, context):
        self.last_agent = self.agent_factory(
            self.browser,
            self.model,
            max_steps=self.max_steps,
            timeout_seconds=self.timeout_seconds,
            checkpoint_callback=context.checkpoint_callback or (lambda value: None),
        )
        return self.last_agent

    def prepare(self, context):
        self.allowed_hosts = tuple(context.allowed_hosts)
        if self.resume_session_state is not None and context.session_state is None:
            context = replace(context, session_state=self.resume_session_state)
            self.resume_session_state = None
        try:
            return self._agent(context).prepare(context)
        except SubmissionHandoffRequested as exc:
            if self.handoff_manager is not None and exc.handoff_id is None:
                try:
                    current_url = self.browser.current_url()
                except Exception:
                    current_url = context.checkpoint.get("draft_url") or context.portal_url
                exc.handoff_id = self.handoff_manager.open(
                    context.task_id,
                    self,
                    exc.reason,
                    current_url,
                    allowed_hosts=context.allowed_hosts,
                )
                self.handoff_id = exc.handoff_id
            raise

    def detach(self, handoff_id: str) -> None:
        self.handoff_id = handoff_id
        self._detached = True

    def reattach(self) -> None:
        self._detached = False
        self.handoff_id = None

    @property
    def detached(self) -> bool:
        return self._detached

    def close(self):
        if not self._detached:
            self.browser.close()

    def submit(self, context, expected_summary):
        return self._agent(context).submit(
            context,
            expected_summary,
            final_submission_allowed=context.final_submission_authorized,
        )
