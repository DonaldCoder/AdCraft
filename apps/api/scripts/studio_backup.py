"""Backup / restore of Studio state: database + object storage + a verification manifest.

  python scripts/studio_backup.py backup  --out /backups/studio-2026-12-07
  python scripts/studio_backup.py restore --src /backups/studio-2026-12-07 [--force]
  python scripts/studio_backup.py verify  --src /backups/studio-2026-12-07

SQLite (default): uses the online backup API, so it is safe while the API runs.
PostgreSQL (STUDIO_DATABASE_URL): shells out to pg_dump / pg_restore.
Object storage: local directory (MEDIA_DATA_DIR/studio) is copied; for S3/MinIO use bucket versioning or `mc mirror`
(the manifest still records every object hash so a mirror can be verified).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _data_dir() -> Path:
    return Path(os.environ.get("MEDIA_DATA_DIR", "data"))


def _sqlite_path() -> Path:
    return _data_dir() / "v2" / "adcraft.sqlite3"


def _pg_url() -> str | None:
    url = os.environ.get("STUDIO_DATABASE_URL")
    return url.replace("+psycopg", "") if url else None


def backup(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"files": {}, "database": None}
    pg = _pg_url()
    if pg:
        dump = out / "studio.pgdump"
        subprocess.run(["pg_dump", "--format=custom", "--file", str(dump), pg], check=True)
        manifest["database"] = {"kind": "postgresql", "file": dump.name, "hash": _sha(dump)}
    else:
        source = _sqlite_path()
        if not source.exists():
            sys.exit(f"SQLite database not found: {source}")
        dest = out / "adcraft.sqlite3"
        with sqlite3.connect(source) as src, sqlite3.connect(dest) as dst:
            src.backup(dst)
        manifest["database"] = {"kind": "sqlite", "file": dest.name, "hash": _sha(dest)}
    storage = _data_dir() / "studio"
    target = out / "objects"
    if storage.exists():
        shutil.copytree(storage, target, dirs_exist_ok=True)
        for path in sorted(target.rglob("*")):
            if path.is_file():
                manifest["files"][str(path.relative_to(target))] = _sha(path)
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def verify(src: Path) -> list[str]:
    manifest = json.loads((src / "MANIFEST.json").read_text())
    problems = []
    db = manifest["database"]
    if _sha(src / db["file"]) != db["hash"]:
        problems.append(f"database dump hash mismatch: {db['file']}")
    for name, expected in manifest["files"].items():
        path = src / "objects" / name
        if not path.exists():
            problems.append(f"missing object: {name}")
        elif _sha(path) != expected:
            problems.append(f"object hash mismatch: {name}")
    if db["kind"] == "sqlite":
        with sqlite3.connect(src / db["file"]) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                problems.append("sqlite integrity_check failed")
    return problems


def restore(src: Path, force: bool) -> None:
    problems = verify(src)
    if problems:
        sys.exit("Refusing to restore, backup is damaged:\n  " + "\n  ".join(problems))
    manifest = json.loads((src / "MANIFEST.json").read_text())
    db = manifest["database"]
    if db["kind"] == "postgresql":
        pg = _pg_url()
        if not pg:
            sys.exit("STUDIO_DATABASE_URL is required to restore a PostgreSQL backup.")
        flags = ["--clean", "--if-exists"] if force else []
        subprocess.run(["pg_restore", *flags, "--dbname", pg, str(src / db["file"])], check=True)
    else:
        target = _sqlite_path()
        if target.exists() and not force:
            sys.exit(f"{target} exists; stop the API and workers, then pass --force to overwrite it.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / db["file"], target)
    objects = src / "objects"
    if objects.exists():
        shutil.copytree(objects, _data_dir() / "studio", dirs_exist_ok=True)
    print("restored; run `python scripts/studio_backup.py verify` and GET /api/studio/v1/ops/health next")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("restore")
    r.add_argument("--src", type=Path, required=True)
    r.add_argument("--force", action="store_true")
    v = sub.add_parser("verify")
    v.add_argument("--src", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "backup":
        manifest = backup(args.out)
        print(f"backup ok: {len(manifest['files'])} objects, database {manifest['database']['kind']}")
    elif args.cmd == "verify":
        problems = verify(args.src)
        print("verify ok" if not problems else "\n".join(problems))
        sys.exit(1 if problems else 0)
    else:
        restore(args.src, args.force)


if __name__ == "__main__":
    main()
