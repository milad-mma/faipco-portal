"""Operator-only storage migration. Run as the backend service account from backend/."""

import argparse
import asyncio
import getpass
import json
import tempfile
from pathlib import Path

from app.db.session import AsyncSessionLocal, engine
from app.services import backup_archive, storage_archive, storage_migration


def verify_pair(database, storage, password):
    with tempfile.TemporaryDirectory(dir=backup_archive.backup_dir()) as tmp:
        info = backup_archive.stage_zip(database, Path(tmp) / "stage", password)
        return storage_archive.restore_storage(storage, password, info, verify_only=True)


async def run(args):
    verified = None
    if args.action in ("verify", "finalize"):
        if not args.database or not args.storage:
            raise SystemExit("Both --database and --storage are required")
        if args.action == "finalize" and not args.restore_tested:
            raise SystemExit("Test restore on a separate host before passing --restore-tested")
        secret = getpass.getpass("Backup password: ") if backup_archive.is_encrypted(args.database) else None
        verified = await asyncio.to_thread(verify_pair, args.database, args.storage, secret)
        print(f"Verified {len(verified)} files and database dump")
        if args.action == "verify":
            return
    async with AsyncSessionLocal() as db, db.begin():
        if args.action == "photo-review":
            from app.services import photo_recovery
            result = await photo_recovery.run(db, args.move_confirmed)
        elif args.action == "check":
            result = await storage_migration.audit(db)
        else:
            result = await storage_migration.migrate(db, finalize=args.action == "finalize", verified=verified)
            if args.action == "finalize" and result["legacy"]:
                raise ValueError("Legacy fields remain. Rolling back.")
    print(json.dumps(result, indent=2))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "copy", "verify", "finalize", "photo-review"))
    parser.add_argument("--move-confirmed", type=int, metavar="COUNT",
                        help="photo-review only: move an exact, fully verified set to a private sibling folder")
    parser.add_argument("--database", type=Path)
    parser.add_argument("--storage", type=Path)
    parser.add_argument("--restore-tested", action="store_true")
    try:
        await run(parser.parse_args())
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
