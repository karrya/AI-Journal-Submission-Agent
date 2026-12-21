from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")
    app_name: str = "学术论文投稿代理"
    environment: str = "development"
    database_url: str = "mysql+pymysql://unset:unset@127.0.0.1/unset"
    alembic_database_url: str | None = None
    test_database_url: str | None = None
    csrf_secret_key: str = ""
    author_registration_password_key: str | None = None
    allowed_origins: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]
    session_idle_minutes: int = Field(default=30, gt=0)
    session_absolute_hours: int = Field(default=8, gt=0)
    session_cookie_secure: bool | None = None
    max_upload_bytes: int = Field(default=100 * 1024 * 1024, le=500 * 1024 * 1024)
    storage_root: str = str(PROJECT_ROOT / "storage")
    manuscript_archive_max_bytes: int = Field(default=100 * 1024 * 1024, le=100 * 1024 * 1024)
    manuscript_staging_root: str | None = None
    kimi_api_key: str | None = None
    kimi_base_url: str = "https://api.moonshot.ai/v1"
    kimi_model: str = "kimi-k3.1-pro"
    kimi_temperature: float = Field(default=0, ge=0, le=2)
    manuscript_model_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    manuscript_model_max_chars: int = Field(default=100_000, ge=1000, le=1_000_000)
    manuscript_poll_interval: float = Field(default=1.0, gt=0, le=60)
    ai_registration_enabled: bool = False
    ai_registration_max_steps: int = Field(default=12, ge=1, le=30)
    ai_registration_timeout_seconds: int = Field(default=480, ge=1, le=600)
    registration_model_timeout_seconds: float = Field(
        default=180.0, gt=0, le=600
    )
    discovery_poll_interval: float = Field(default=1.0, gt=0, le=60)
    discovery_respect_robots: bool = True
    discovery_interactive_browser: bool = False
    discovery_challenge_timeout_seconds: int = Field(default=600, ge=1, le=3600)
    discovery_challenge_poll_seconds: float = Field(default=2.0, gt=0, le=30)
    registration_generic_ai_enabled: bool = False
    registration_terms_authorized: bool = True
    registration_respect_robots: bool = True
    registration_trust_expansion_requires_approval: bool = True
    registration_browser_locale: str = "en-US"
    registration_browser_timezone: str | None = None
    registration_proxy_url: str | None = None
    registration_mailbox_enabled: bool = False
    registration_email_poll_seconds: float = Field(default=5.0, gt=0, le=60)
    registration_email_timeout_seconds: int = Field(default=180, ge=1, le=900)
    registration_challenge_poll_seconds: float = Field(
        default=2.0, gt=0, le=30
    )
    registration_challenge_timeout_seconds: int = Field(
        default=1800, ge=1, le=3600
    )
    registration_imap_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    submission_em_automation_enabled: bool = False
    submission_ai_automation_enabled: bool = False
    submission_ai_max_steps: int = Field(default=80, ge=10, le=200)
    submission_ai_timeout_seconds: int = Field(default=900, ge=30, le=3600)
    submission_model_timeout_seconds: float = Field(default=180.0, gt=0, le=600)
    submission_automation_allow_loopback: bool = False
    submission_worker_poll_interval: float = Field(default=2.0, gt=0, le=60)
    submission_worker_max_concurrency: int = Field(default=1, ge=1, le=4)
    submission_keychain_service: str = "academic-submission-agent"


@lru_cache
def get_settings() -> Settings:
    return Settings()
