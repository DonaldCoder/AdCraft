#!/usr/bin/env python3
"""Mirror AdCraft's runtime data to Replit App Storage so it survives redeploys.

A published Replit app starts from a fresh filesystem on every deploy, so the
SQLite database, generated media, and the API's credential file (.env) would
otherwise be lost. This tool keeps a copy of them in the project's App Storage
bucket:

  restore   Make the local data directory and credential file match the bucket.
            Run once before the API starts.
  backup    Upload new/changed files and delete objects for removed files.
  daemon    Run `backup` every --interval seconds; on SIGTERM/SIGINT run a
            final backup and exit.

It uses only the Python standard library. Authentication goes through the
Replit sidecar (127.0.0.1:1106), which exchanges the Repl identity for a
short-lived Google Cloud Storage token.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Iterator
from urllib.parse import quote
import urllib.request

SIDECAR = "http://127.0.0.1:1106"
GCS_HOST = "storage.googleapis.com"
SQLITE_SUFFIXES = (".sqlite3", ".sqlite", ".db")
# Lock files and SQLite side files are recreated by the API; never mirror them.
EXCLUDED_SUFFIXES = (".lock", "-journal", "-wal", "-shm", ".tmp", ".partial")
CHUNK = 1024 * 1024


def log(message: str) -> None:
    print(f"[storage-sync] {message}", flush=True)


class StorageError(RuntimeError):
    pass


class Bucket:
    """Minimal Google Cloud Storage JSON API client for one bucket."""

    def __init__(self, bucket_id: str) -> None:
        self.bucket_id = bucket_id
        self._token: str | None = None
        self._token_expires_at = 0.0
        self._lock = threading.Lock()

    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expires_at - 120:
                return self._token
            with urllib.request.urlopen(f"{SIDECAR}/credential", timeout=30) as response:
                subject_token = json.load(response)["access_token"]
            body = json.dumps(
                {
                    "audience": "replit",
                    "subject_token_type": "access_token",
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                    "scope": "https://www.googleapis.com/auth/cloud-platform",
                    "subject_token": subject_token,
                }
            ).encode()
            request = urllib.request.Request(
                f"{SIDECAR}/token",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.load(response)
            self._token = payload["access_token"]
            self._token_expires_at = time.time() + int(payload.get("expires_in", 600))
            return self._token

    def _request(
        self,
        method: str,
        path: str,
        *,
        body=None,
        headers: dict[str, str] | None = None,
        expected: tuple[int, ...] = (200,),
    ) -> http.client.HTTPResponse:
        connection = http.client.HTTPSConnection(GCS_HOST, timeout=300)
        all_headers = {"Authorization": f"Bearer {self._access_token()}", **(headers or {})}
        connection.request(method, path, body=body, headers=all_headers)
        response = connection.getresponse()
        if response.status not in expected:
            detail = response.read(500).decode("utf-8", "replace")
            connection.close()
            raise StorageError(f"{method} {path.split('?')[0]} -> HTTP {response.status}: {detail}")
        return response

    def _object_path(self, name: str) -> str:
        return f"/storage/v1/b/{quote(self.bucket_id, safe='')}/o/{quote(name, safe='')}"

    def list(self, prefix: str) -> dict[str, dict]:
        objects: dict[str, dict] = {}
        page_token = ""
        while True:
            query = f"prefix={quote(prefix, safe='')}&fields=items(name,size,md5Hash),nextPageToken"
            if page_token:
                query += f"&pageToken={quote(page_token, safe='')}"
            response = self._request("GET", f"/storage/v1/b/{quote(self.bucket_id, safe='')}/o?{query}")
            payload = json.load(response)
            for item in payload.get("items", []):
                objects[item["name"]] = item
            page_token = payload.get("nextPageToken", "")
            if not page_token:
                return objects

    def download(self, name: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        response = self._request("GET", f"{self._object_path(name)}?alt=media")
        fd, temporary = tempfile.mkstemp(prefix=".restore-", dir=destination.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                while chunk := response.read(CHUNK):
                    handle.write(chunk)
            os.replace(temporary, destination)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def upload(self, name: str, source: Path) -> None:
        size = source.stat().st_size
        path = (
            f"/upload/storage/v1/b/{quote(self.bucket_id, safe='')}/o"
            f"?uploadType=media&name={quote(name, safe='')}"
        )
        with source.open("rb") as handle:
            response = self._request(
                "POST",
                path,
                body=handle,
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)},
            )
            response.read()

    def delete(self, name: str) -> None:
        self._request("DELETE", self._object_path(name), expected=(204, 404)).read()


def md5_base64(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode()


def is_excluded(relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    return name.startswith(".restore-") or name.endswith(EXCLUDED_SUFFIXES)


def walk_files(root: Path) -> Iterator[tuple[str, Path]]:
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            relative = path.relative_to(root).as_posix()
            if not is_excluded(relative):
                yield relative, path


class Mirror:
    def __init__(self, bucket: Bucket, prefix: str, data_dir: Path, env_file: Path) -> None:
        self.bucket = bucket
        self.data_prefix = f"{prefix.strip('/')}/data/"
        self.env_object = f"{prefix.strip('/')}/config/api.env"
        self.data_dir = data_dir
        self.env_file = env_file
        # (size, mtime_ns) -> md5 cache so unchanged media is not re-hashed every cycle.
        self._hash_cache: dict[str, tuple[int, int, str]] = {}

    def _cached_md5(self, path: Path) -> str:
        stat = path.stat()
        key = str(path)
        cached = self._hash_cache.get(key)
        if cached and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
            return cached[2]
        digest = md5_base64(path)
        self._hash_cache[key] = (stat.st_size, stat.st_mtime_ns, digest)
        return digest

    def restore(self) -> None:
        remote = self.bucket.list(self.data_prefix)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        downloaded = 0
        for name, item in remote.items():
            relative = name[len(self.data_prefix):]
            if not relative or is_excluded(relative):
                continue
            destination = self.data_dir / relative
            if destination.is_file() and md5_base64(destination) == item.get("md5Hash"):
                continue
            self.bucket.download(name, destination)
            downloaded += 1
        remote_relatives = {name[len(self.data_prefix):] for name in remote}
        removed = 0
        for relative, path in list(walk_files(self.data_dir)):
            if relative not in remote_relatives:
                path.unlink()
                removed += 1
        log(f"Restored data: {len(remote)} object(s) in storage, {downloaded} downloaded, {removed} stale local file(s) removed.")

        env_remote = self.bucket.list(self.env_object)
        if self.env_object in env_remote:
            self.bucket.download(self.env_object, self.env_file)
            os.chmod(self.env_file, 0o600)
            log("Restored API credential file from storage.")
        else:
            log("No saved API credential file in storage yet.")

    def backup(self, *, settle_seconds: float = 0.0) -> None:
        remote = self.bucket.list(self.data_prefix)
        now = time.time()
        local: set[str] = set()
        uploaded = 0
        with tempfile.TemporaryDirectory(prefix="adcraft-backup-") as scratch:
            for relative, path in walk_files(self.data_dir):
                local.add(relative)
                name = self.data_prefix + relative
                try:
                    if relative.endswith(SQLITE_SUFFIXES):
                        source = Path(scratch) / "snapshot.sqlite"
                        snapshot_sqlite(path, source)
                        digest = md5_base64(source)
                    else:
                        if settle_seconds and now - path.stat().st_mtime < settle_seconds:
                            # Still being written; pick it up on a later cycle.
                            if name in remote:
                                continue
                            local.discard(relative)
                            continue
                        source = path
                        digest = self._cached_md5(path)
                except FileNotFoundError:
                    local.discard(relative)
                    continue
                if remote.get(name, {}).get("md5Hash") == digest:
                    continue
                self.bucket.upload(name, source)
                uploaded += 1
        deleted = 0
        for name in remote:
            if name[len(self.data_prefix):] not in local:
                self.bucket.delete(name)
                deleted += 1

        if self.env_file.is_file():
            env_remote = self.bucket.list(self.env_object)
            if env_remote.get(self.env_object, {}).get("md5Hash") != md5_base64(self.env_file):
                self.bucket.upload(self.env_object, self.env_file)
                uploaded += 1
        if uploaded or deleted:
            log(f"Backup: {uploaded} uploaded, {deleted} deleted.")


def snapshot_sqlite(source: Path, destination: Path) -> None:
    """Take a consistent copy of a live SQLite database."""

    destination.unlink(missing_ok=True)
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    try:
        target_connection = sqlite3.connect(destination)
        try:
            source_connection.backup(target_connection)
        finally:
            target_connection.close()
    finally:
        source_connection.close()


def run_daemon(mirror: Mirror, interval: float) -> None:
    stop = threading.Event()

    def handle_signal(signum, _frame) -> None:
        log(f"Received signal {signum}; running final backup.")
        stop.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    log(f"Backing up every {interval:g}s.")
    while not stop.wait(interval):
        try:
            mirror.backup(settle_seconds=10)
        except Exception as error:  # Keep the daemon alive; report and retry next cycle.
            log(f"ERROR during backup: {error}")
    mirror.backup()
    log("Final backup complete.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("restore", "backup", "daemon"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--prefix", default=os.environ.get("ADCRAFT_STORAGE_PREFIX", "adcraft"))
    parser.add_argument("--interval", type=float, default=60.0)
    args = parser.parse_args()

    bucket_id = os.environ.get("DEFAULT_OBJECT_STORAGE_BUCKET_ID", "").strip()
    if not bucket_id:
        log("ERROR: DEFAULT_OBJECT_STORAGE_BUCKET_ID is not set; App Storage is required for persistence.")
        return 2
    mirror = Mirror(Bucket(bucket_id), args.prefix, args.data_dir.resolve(), args.env_file.resolve())

    if args.command == "restore":
        mirror.restore()
    elif args.command == "backup":
        mirror.backup()
    else:
        run_daemon(mirror, args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
