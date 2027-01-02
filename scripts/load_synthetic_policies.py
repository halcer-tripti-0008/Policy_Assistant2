"""Load and ingest the synthetic Northstar Demo Corp policy dataset into the database.

Usage (inside Docker):
    docker compose exec api python -m scripts.load_synthetic_policies
"""
import asyncio
import json
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from starlette.datastructures import Headers

from app.db.session import SessionLocal
from app.models.document import Document
from app.models.enums import UserRole
from app.models.user import User
from app.services.document_service import DocumentService
from app.services.ingestion_service import IngestionService

DATASET_DIR = Path(__file__).resolve().parent.parent / "data" / "synthetic_policies"


async def _run() -> int:
    manifest = json.loads((DATASET_DIR / "manifest.json").read_text(encoding="utf-8"))

    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.role == UserRole.ADMIN.value, User.is_active.is_(True)))
        if admin is None:
            print("No active admin user found. Run `python -m scripts.bootstrap_admin` first.")
            return 1

        doc_service = DocumentService(db=db)
        ingestion_service = IngestionService(db=db)
        created_by_title: dict[str, uuid.UUID] = {}

        for entry in manifest:
            file_path = DATASET_DIR / entry["file"]
            raw = file_path.read_bytes()
            upload = UploadFile(
                filename=entry["file"],
                file=BytesIO(raw),
                headers=Headers({"content-type": "text/markdown"}),
            )
            eff_date = date.fromisoformat(entry["effective_date"])
            supersedes_title = entry.get("supersedes_title")

            if supersedes_title and supersedes_title in created_by_title:
                detail = await doc_service.update_document(
                    document_id=created_by_title[supersedes_title],
                    title=None,
                    category=None,
                    description=entry.get("description"),
                    version_label=entry["version_label"],
                    effective_date=eff_date,
                    file=upload,
                    actor=admin,
                )
                doc_id = detail.id
                version_id = detail.versions[0].id
            else:
                existing = db.scalar(
                    select(Document).where(
                        Document.title == entry["title"],
                        Document.is_deleted.is_(False),
                    )
                )
                if existing is not None:
                    created_by_title[entry["title"]] = existing.id
                    print(f"Skipping existing document: {entry['title']}")
                    continue

                detail = await doc_service.create_document(
                    title=entry["title"],
                    category=entry["category"],
                    version_label=entry["version_label"],
                    effective_date=eff_date,
                    description=entry.get("description"),
                    file=upload,
                    actor=admin,
                )
                doc_id = detail.id
                version_id = detail.versions[0].id
                created_by_title[entry["title"]] = doc_id

            result = ingestion_service.process_version(document_id=doc_id, version_id=version_id)
            print(
                f"Ingested {entry['file']} -> doc={doc_id} status={result.status} "
                f"current={result.is_current} chunks={result.chunk_count}"
            )

    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
