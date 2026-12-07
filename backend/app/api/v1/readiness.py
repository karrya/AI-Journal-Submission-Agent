import importlib.util
import logging
import shutil
from pathlib import Path

from app.core.config import get_settings

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.schemas.common import HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/health", tags=["health"])


def manuscript_pipeline_readiness() -> dict[str, str]:
    settings = get_settings()
    formal = Path(settings.storage_root).expanduser().resolve()
    staging = Path(
        settings.manuscript_staging_root or formal / "manuscript-staging"
    ).expanduser().resolve()
    parsers_available = all(
        importlib.util.find_spec(name) is not None for name in ("docx", "pypdf", "PIL")
    )
    staging_valid = staging != formal and not staging.is_relative_to(formal / "authors")
    return {
        "libarchive": "available" if importlib.util.find_spec("libarchive") else "unavailable",
        "document_parsers": "available" if parsers_available else "unavailable",
        "libreoffice": "available" if shutil.which("soffice") else "unavailable",
        "model": "configured" if settings.kimi_api_key else "not_configured",
        "staging": "valid" if staging_valid else "invalid",
    }


@router.get("/ready", response_model=HealthResponse)
def readiness(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("数据库就绪检查失败（%s）", type(exc).__name__)
        raise AppError(
            status_code=503,
            code="DATABASE_UNAVAILABLE",
            message="数据库暂不可用",
        ) from None
    return {"status": "ok"}
