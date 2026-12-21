from dataclasses import dataclass


@dataclass(frozen=True)
class RouteContract:
    method: str
    path: str
    response_schema: str


CONTRACTS: tuple[RouteContract, ...] = (
    RouteContract("GET", "/health", "HealthResponse"),
    RouteContract("GET", "/health/ready", "HealthResponse"),
    RouteContract("POST", "/auth/login", "LoginResponse"),
    RouteContract("POST", "/auth/logout", "None"),
    RouteContract("GET", "/auth/me", "UserResponse"),
    RouteContract("GET", "/auth/csrf", "CsrfResponse"),
    RouteContract("POST", "/auth/change-password", "None"),
    RouteContract("GET", "/publishers/options", "PublisherOptionsResponse"),
    RouteContract("GET", "/journals/options", "JournalOptionsResponse"),
    RouteContract("GET", "/publishers/search", "PublisherSearchResponse"),
    RouteContract("GET", "/journals/search", "JournalSearchResponse"),
    RouteContract("POST", "/journals/identify", "IdentifyResponse"),
    RouteContract("POST", "/journals/{journal_id}/confirm-identity", "JournalCandidate"),
    RouteContract("GET", "/tasks/{task_id}", "TaskResponse"),
    RouteContract("POST", "/tasks/{task_id}/retry", "TaskResponse"),
    RouteContract("POST", "/tasks/{task_id}/cancel", "TaskResponse"),
    RouteContract("POST", "/tasks/{task_id}/confirm-candidate", "TaskResponse"),
    RouteContract(
        "GET", "/journals/{journal_id}/submission-portals", "SubmissionPortalListResponse"
    ),
    RouteContract(
        "POST", "/journals/{journal_id}/submission-portals", "SubmissionPortalResponse"
    ),
    RouteContract("GET", "/registration/publishers", "PublisherSupportListResponse"),
    RouteContract(
        "GET", "/registration/publishers/{publisher_id}/journals", "JournalOptionsResponse"
    ),
    RouteContract(
        "PUT", "/registration/publishers/{publisher_id}/support", "PublisherSupportResponse"
    ),
    RouteContract("POST", "/registration/tasks", "RegistrationTaskResponse"),
    RouteContract("GET", "/registration/tasks", "RegistrationTaskPage"),
    RouteContract("GET", "/registration/accounts", "RegistrationAccountPage"),
    RouteContract("GET", "/registration/tasks/{task_id}", "RegistrationTaskResponse"),
    RouteContract("DELETE", "/registration/tasks/{task_id}", "None"),
    RouteContract("GET", "/registration/tasks/{task_id}/handoff", "RegistrationHandoffResponse"),
    RouteContract("POST", "/registration/tasks/{task_id}/resume", "RegistrationTaskResponse"),
    RouteContract(
        "POST",
        "/registration/tasks/{task_id}/reconcile",
        "RegistrationTaskResponse",
    ),
    RouteContract(
        "POST",
        "/registration/tasks/{task_id}/manual-browser",
        "ManualBrowserResponse",
    ),
    RouteContract(
        "POST",
        "/registration/tasks/{task_id}/manual-confirm",
        "RegistrationTaskResponse",
    ),
    RouteContract(
        "POST", "/registration/tasks/{task_id}/cancel", "RegistrationTaskResponse"
    ),
    RouteContract(
        "POST", "/registration/tasks/{task_id}/retry", "RegistrationTaskResponse"
    ),
    RouteContract(
        "GET",
        "/registration/mailbox-authorizations",
        "MailboxAuthorizationListResponse",
    ),
    RouteContract(
        "POST",
        "/registration/mailbox-authorizations",
        "MailboxAuthorizationResponse",
    ),
    RouteContract(
        "DELETE",
        "/registration/mailbox-authorizations/{authorization_id}",
        "MailboxAuthorizationResponse",
    ),
    RouteContract(
        "POST",
        "/registration/tasks/{task_id}/confirmation-challenges",
        "RegistrationConfirmationChallengeResponse",
    ),
    RouteContract(
        "POST",
        "/registration/tasks/{task_id}/confirm-submission",
        "RegistrationTaskResponse",
    ),
    RouteContract(
        "POST", "/registration/tasks/{task_id}/handoff", "RegistrationTaskResponse"
    ),
    RouteContract(
        "PATCH",
        "/registration/submission-portals/{portal_id}",
        "SubmissionPortalResponse",
    ),
    RouteContract("GET", "/users", "UserPage"),
    RouteContract("POST", "/users", "ManagedUserResponse"),
    RouteContract("GET", "/users/{user_id}", "ManagedUserResponse"),
    RouteContract("PATCH", "/users/{user_id}", "ManagedUserResponse"),
    RouteContract("POST", "/users/{user_id}/reset-password", "None"),
    RouteContract("GET", "/authors", "AuthorPage"),
    RouteContract("POST", "/author-profiles", "AuthorProfileResponse"),
    RouteContract("GET", "/author-profiles/{author_id}", "AuthorProfileResponse"),
    RouteContract("PUT", "/author-profiles/{author_id}", "AuthorProfileResponse"),
    RouteContract(
        "POST",
        "/author-profile-imports/parse",
        "AuthorProfileImportResponse",
    ),
    RouteContract("POST", "/authors", "AuthorResponse"),
    RouteContract("GET", "/authors/{author_id}", "AuthorResponse"),
    RouteContract("PATCH", "/authors/{author_id}", "AuthorResponse"),
    RouteContract("DELETE", "/authors/{author_id}", "None"),
    RouteContract(
        "GET",
        "/authors/{author_id}/registration-password",
        "AuthorRegistrationPasswordStatus",
    ),
    RouteContract(
        "PUT",
        "/authors/{author_id}/registration-password",
        "AuthorRegistrationPasswordStatus",
    ),
    RouteContract(
        "POST",
        "/authors/{author_id}/registration-password/reveal",
        "AuthorRegistrationPasswordReveal",
    ),
    RouteContract(
        "DELETE",
        "/authors/{author_id}/registration-password",
        "AuthorRegistrationPasswordStatus",
    ),
    RouteContract("GET", "/authors/{author_id}/emails", "EmailPage"),
    RouteContract("POST", "/authors/{author_id}/emails", "EmailResponse"),
    RouteContract("PATCH", "/authors/{author_id}/emails/{email_id}", "EmailResponse"),
    RouteContract("DELETE", "/authors/{author_id}/emails/{email_id}", "None"),
    RouteContract("GET", "/institutions", "InstitutionPage"),
    RouteContract("POST", "/institutions", "InstitutionResponse"),
    RouteContract("GET", "/institutions/{institution_id}", "InstitutionResponse"),
    RouteContract("PATCH", "/institutions/{institution_id}", "InstitutionResponse"),
    RouteContract("DELETE", "/institutions/{institution_id}", "None"),
    RouteContract("GET", "/authors/{author_id}/institutions", "AuthorInstitutionPage"),
    RouteContract("POST", "/authors/{author_id}/institutions", "AuthorInstitutionResponse"),
    RouteContract(
        "PATCH",
        "/authors/{author_id}/institutions/{link_id}",
        "AuthorInstitutionResponse",
    ),
    RouteContract("DELETE", "/authors/{author_id}/institutions/{link_id}", "None"),
    RouteContract("GET", "/author-authorizations/options", "AuthorizationOptionsResponse"),
    RouteContract("GET", "/author-authorizations", "AuthorizationPage"),
    RouteContract("POST", "/author-authorizations", "AuthorizationResponse"),
    RouteContract(
        "GET", "/author-authorizations/{authorization_id}", "AuthorizationResponse"
    ),
    RouteContract(
        "PATCH", "/author-authorizations/{authorization_id}", "AuthorizationResponse"
    ),
    RouteContract(
        "POST",
        "/author-authorizations/{authorization_id}/revoke",
        "AuthorizationResponse",
    ),
    RouteContract("GET", "/manuscripts", "ManuscriptPage"),
    RouteContract("POST", "/manuscripts", "ManuscriptResponse"),
    RouteContract("GET", "/manuscripts/{manuscript_id}", "ManuscriptResponse"),
    RouteContract("PATCH", "/manuscripts/{manuscript_id}", "ManuscriptResponse"),
    RouteContract("DELETE", "/manuscripts/{manuscript_id}", "None"),
    RouteContract("POST", "/manuscript-imports", "ImportJobResponse"),
    RouteContract("GET", "/manuscript-imports", "ImportJobPage"),
    RouteContract("GET", "/manuscript-imports/{job_id}", "ImportJobResponse"),
    RouteContract("POST", "/manuscript-imports/{job_id}/cancel", "ImportJobResponse"),
    RouteContract("POST", "/manuscript-imports/{job_id}/retry", "ImportJobResponse"),
    RouteContract("GET", "/manuscript-imports/{job_id}/review", "ImportReviewResponse"),
    RouteContract("PATCH", "/manuscript-imports/{job_id}/items/{item_id}", "ImportItemReviewResponse"),
    RouteContract("PATCH", "/manuscript-imports/{job_id}/candidates/{candidate_id}", "MetadataCandidateReviewResponse"),
    RouteContract("POST", "/manuscript-imports/{job_id}/confirm", "ConfirmImportResponse"),
    RouteContract("POST", "/manuscripts/{manuscript_id}/versions/{version_id}/documents/generate", "GenerationJobResponse"),
    RouteContract("GET", "/manuscripts/{manuscript_id}/versions/{version_id}/documents", "DocumentListResponse"),
    RouteContract("POST", "/manuscript-generation-jobs/{job_id}/cancel", "GenerationJobResponse"),
    RouteContract("POST", "/manuscript-generation-jobs/{job_id}/retry", "GenerationJobResponse"),
    RouteContract("GET", "/manuscript-generation-jobs/{job_id}", "GenerationJobResponse"),
    RouteContract("GET", "/manuscript-documents/{document_id}", "ManuscriptDocumentResponse"),
    RouteContract("PUT", "/manuscript-documents/{document_id}", "ManuscriptDocumentResponse"),
    RouteContract("POST", "/manuscript-documents/{document_id}/approve", "GenerationJobResponse"),
    RouteContract("POST", "/manuscript-documents/{document_id}/regenerate", "GenerationJobResponse"),
    RouteContract(
        "GET", "/manuscripts/{manuscript_id}/submissions", "SubmissionPage"
    ),
    RouteContract(
        "POST", "/manuscripts/{manuscript_id}/submissions", "SubmissionResponse"
    ),
    RouteContract(
        "POST",
        "/manuscripts/{manuscript_id}/ai-submissions",
        "SubmissionTaskResponse",
    ),
    RouteContract("GET", "/submissions/{submission_id}", "SubmissionResponse"),
    RouteContract(
        "GET", "/submissions/{submission_id}/tasks/latest", "SubmissionTaskResponse"
    ),
    RouteContract(
        "GET", "/submissions/{submission_id}/evidence", "SubmissionEvidenceListResponse"
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/prepare", "SubmissionTaskResponse"
    ),
    RouteContract(
        "GET",
        "/submissions/{submission_id}/confirmation-context",
        "SubmissionConfirmationContextResponse",
    ),
    RouteContract(
        "POST",
        "/submissions/{submission_id}/confirmation-challenges",
        "SubmissionConfirmationChallengeResponse",
    ),
    RouteContract(
        "POST",
        "/submissions/{submission_id}/confirm-submission",
        "SubmissionTaskResponse",
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/reconcile", "SubmissionResponse"
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/cancel", "SubmissionTaskResponse"
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/retry", "SubmissionTaskResponse"
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/resume", "SubmissionTaskResponse"
    ),
    RouteContract(
        "POST", "/submissions/{submission_id}/transitions", "SubmissionResponse"
    ),
    RouteContract(
        "GET",
        "/submissions/{submission_id}/history",
        "SubmissionHistoryListResponse",
    ),
    RouteContract(
        "POST",
        "/submissions/{submission_id}/evidence",
        "SubmissionEvidenceResponse",
    ),
    RouteContract(
        "GET",
        "/submissions/{submission_id}/evidence/{evidence_id}",
        "EvidenceContent",
    ),
    RouteContract(
        "POST", "/manuscripts/{manuscript_id}/archive", "ManuscriptResponse"
    ),
    RouteContract("GET", "/journal-accounts", "JournalAccountPage"),
    RouteContract("POST", "/journal-accounts", "JournalAccountResponse"),
    RouteContract("GET", "/journal-accounts/{account_id}", "JournalAccountResponse"),
    RouteContract("PATCH", "/journal-accounts/{account_id}", "JournalAccountResponse"),
    RouteContract(
        "POST",
        "/journal-accounts/{account_id}/revoke-session",
        "JournalAccountResponse",
    ),
    RouteContract("GET", "/manuscripts/{manuscript_id}/authors", "ManuscriptAuthorList"),
    RouteContract("PUT", "/manuscripts/{manuscript_id}/authors", "ManuscriptAuthorList"),
    RouteContract("GET", "/manuscripts/{manuscript_id}/versions", "ManuscriptVersionPage"),
    RouteContract(
        "POST", "/manuscripts/{manuscript_id}/versions", "ManuscriptVersionResponse"
    ),
    RouteContract(
        "GET",
        "/manuscripts/{manuscript_id}/versions/{version_id}",
        "ManuscriptVersionResponse",
    ),
    RouteContract(
        "GET", "/manuscripts/{manuscript_id}/versions/{version_id}/files", "FilePage"
    ),
    RouteContract(
        "POST",
        "/manuscripts/{manuscript_id}/versions/{version_id}/files",
        "FileResponse",
    ),
    RouteContract("GET", "/files/{file_id}", "FileResponse"),
    RouteContract("GET", "/files/{file_id}/download", "FileContent"),
    RouteContract("DELETE", "/files/{file_id}", "None"),
    RouteContract("GET", "/publishers", "PublisherPage"),
    RouteContract("POST", "/publishers", "PublisherResponse"),
    RouteContract("GET", "/publishers/{publisher_id}", "PublisherResponse"),
    RouteContract("PATCH", "/publishers/{publisher_id}", "PublisherResponse"),
    RouteContract("DELETE", "/publishers/{publisher_id}", "None"),
    RouteContract("GET", "/journals", "JournalPage"),
    RouteContract("POST", "/journals", "JournalResponse"),
    RouteContract("GET", "/journals/{journal_id}", "JournalResponse"),
    RouteContract("PATCH", "/journals/{journal_id}", "JournalResponse"),
    RouteContract("DELETE", "/journals/{journal_id}", "None"),
    RouteContract("GET", "/dashboard/summary", "DashboardSummary"),
    RouteContract("GET", "/audit-logs", "AuditLogPage"),
    RouteContract("GET", "/audit-logs/{log_id}", "AuditLogResponse"),
)
