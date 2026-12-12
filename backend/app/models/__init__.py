from app.models.audit import OperationLog
from app.models.auth import AuthSession, Role, User, UserRole
from app.models.authors import (
    Author,
    AuthorAuthorization,
    AuthorEmail,
    AuthorInstitution,
    Institution,
)
from app.models.base import Base, new_uuid, utc_now
from app.models.discovery import (
    DiscoveryTask,
    JournalDiscoveryLog,
    JournalSourceSnapshot,
    JournalSubmissionPortal,
)
from app.models.files import FileFamily, ManuscriptFile
from app.models.journals import Journal, Publisher
from app.models.manuscripts import Manuscript, ManuscriptAuthor, ManuscriptVersion
from app.models.manuscript_pipeline import (
    ManuscriptDocument,
    ManuscriptDocumentRendition,
    ManuscriptGenerationJob,
    ManuscriptImportItem,
    ManuscriptImportJob,
    ManuscriptMetadataCandidate,
)
from app.models.registration import (
    RegistrationConfirmation,
    RegistrationMailboxAuthorization,
    RegistrationTask,
)
from app.models.submission_accounts import JournalAccount
from app.models.submission_automation import (
    SubmissionConfirmation,
    SubmissionEvidence,
    SubmissionFile,
    SubmissionTask,
)
from app.models.submissions import (
    TERMINAL_SUBMISSION_STATUSES,
    Submission,
    SubmissionStatusHistory,
)

__all__ = [
    "Author",
    "AuthorAuthorization",
    "AuthorEmail",
    "AuthorInstitution",
    "AuthSession",
    "Base",
    "DiscoveryTask",
    "FileFamily",
    "Institution",
    "Journal",
    "JournalDiscoveryLog",
    "JournalAccount",
    "JournalSourceSnapshot",
    "JournalSubmissionPortal",
    "Manuscript",
    "ManuscriptAuthor",
    "ManuscriptFile",
    "ManuscriptVersion",
    "ManuscriptDocument",
    "ManuscriptDocumentRendition",
    "ManuscriptGenerationJob",
    "ManuscriptImportItem",
    "ManuscriptImportJob",
    "ManuscriptMetadataCandidate",
    "OperationLog",
    "Publisher",
    "RegistrationConfirmation",
    "RegistrationMailboxAuthorization",
    "RegistrationTask",
    "Role",
    "Submission",
    "SubmissionConfirmation",
    "SubmissionEvidence",
    "SubmissionFile",
    "SubmissionStatusHistory",
    "SubmissionTask",
    "TERMINAL_SUBMISSION_STATUSES",
    "User",
    "UserRole",
    "new_uuid",
    "utc_now",
]
