"""Preview or delete duplicate generated documents and their physical files."""

import argparse
import json

from app.core.database import SessionLocal
from app.services.generated_document_cleanup import cleanup_generated_documents
from app.services.storage import StorageService


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete duplicate database records and physical files. Default is preview only.",
    )
    args = parser.parse_args()
    db = SessionLocal()
    storage = StorageService()
    errors = []
    try:
        result = cleanup_generated_documents(db, storage, apply=args.apply)
        if args.apply:
            db.commit()
            for path in result.paths:
                try:
                    storage.remove(path)
                except OSError as exc:
                    errors.append({"path": str(path), "error": type(exc).__name__})
        else:
            db.rollback()
    finally:
        db.close()
    print(json.dumps({
        "mode": "apply" if args.apply else "preview",
        "documents": result.documents,
        "renditions": result.renditions,
        "generation_jobs": result.generation_jobs,
        "files": result.files,
        "families": result.families,
        "physical_delete_errors": errors,
    }, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
