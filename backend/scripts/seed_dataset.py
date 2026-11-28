#!/usr/bin/env python3
"""Seed a local CSV file as a Dataset record for a given user.

Usage (from backend/):
    python scripts/seed_dataset.py \
        --file ../innova-dataset-hour-with-covs.csv \
        --name "innova-dataset-hour-with-covs.csv" \
        --category DEMAND \
        --user-email demo@digires.eu

The file is copied into the uploads/users/<user_id>/datasets/ directory and
a Dataset row is inserted into the database.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
import uuid
from pathlib import Path

# Ensure the backend package is on the path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType
from app.models.user import User
from app.services.library_service import UPLOAD_DIR, LibraryService


async def seed(
    src: Path,
    name: str,
    description: str | None,
    category: DatasetCategory,
    user_email: str,
) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.email == user_email))
        user = result.scalar_one_or_none()
        if user is None:
            print(f"User {user_email!r} not found in database.", file=sys.stderr)
            sys.exit(1)

        dest_dir = UPLOAD_DIR / "users" / str(user.id) / "datasets"
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = f"{uuid.uuid4().hex}_{src.name}"
        dest_path = dest_dir / safe_name
        shutil.copy2(src, dest_path)

        relative_path = str(dest_path.relative_to(UPLOAD_DIR))
        file_size_bytes = dest_path.stat().st_size
        row_count = LibraryService.count_csv_rows(dest_path)
        meta = LibraryService.extract_csv_metadata(dest_path)

        ds = Dataset(
            workspace_id=None,
            name=name,
            description=description,
            file_type=FileType.CSV,
            category=category,
            file_path=relative_path,
            file_size_bytes=file_size_bytes,
            row_count=row_count,
            metadata_=meta,
            tags=[],
            uploaded_by=user.id,
        )
        db.add(ds)
        await db.commit()
        await db.refresh(ds)

        print(f"Dataset created: id={ds.id}  name={ds.name!r}  rows={ds.row_count}")
        print(f"  stored at: {dest_path}")
        if meta and "columns" in meta:
            col_preview = ", ".join(meta["columns"][:6])
            suffix = "..." if len(meta["columns"]) > 6 else ""
            print(f"  columns: {col_preview}{suffix}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed a CSV dataset into the database")
    parser.add_argument("--file", required=True, help="Path to the CSV file")
    parser.add_argument("--name", required=True, help="Display name for the dataset")
    parser.add_argument("--description", default=None, help="Optional description")
    parser.add_argument(
        "--category",
        choices=[c.value for c in DatasetCategory],
        default="OTHER",
        help="Dataset category (default: OTHER)",
    )
    parser.add_argument("--user-email", required=True, help="Email of the owning user")
    args = parser.parse_args()

    src = Path(args.file).resolve()
    if not src.exists():
        print(f"File not found: {src}", file=sys.stderr)
        sys.exit(1)

    asyncio.run(
        seed(
            src=src,
            name=args.name,
            description=args.description,
            category=DatasetCategory(args.category),
            user_email=args.user_email,
        )
    )


if __name__ == "__main__":
    main()
