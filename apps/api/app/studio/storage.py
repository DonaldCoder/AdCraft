"""Object-storage port for Studio files; local filesystem adapter (S3/MinIO lands in m4)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol


class ObjectStorage(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


class LocalObjectStorage:
    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if self._root.resolve() not in path.parents:
            raise ValueError("Storage key escapes the storage root.")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + f".tmp{os.getpid()}")
        temporary.write_bytes(data)
        os.replace(temporary, path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


class S3ObjectStorage:
    """S3 / MinIO adapter (boto3 imported lazily so SQLite/local deployments need no extra dependency)."""

    def __init__(self, *, bucket: str, endpoint_url: str | None = None, access_key: str | None = None,
                 secret_key: str | None = None, region: str = "us-east-1", prefix: str = "", client: object | None = None) -> None:
        if client is None:
            import boto3

            client = boto3.client("s3", endpoint_url=endpoint_url, aws_access_key_id=access_key, aws_secret_access_key=secret_key, region_name=region)
        self._client, self._bucket, self._prefix = client, bucket, prefix.strip("/")

    def _key(self, key: str) -> str:
        if ".." in key.split("/") or key.startswith("/"):
            raise ValueError("Storage key escapes the storage root.")
        return f"{self._prefix}/{key}" if self._prefix else key

    def put(self, key: str, data: bytes) -> None:
        self._client.put_object(Bucket=self._bucket, Key=self._key(key), Body=data)  # type: ignore[attr-defined]

    def get(self, key: str) -> bytes:
        try:
            return self._client.get_object(Bucket=self._bucket, Key=self._key(key))["Body"].read()  # type: ignore[attr-defined]
        except Exception as error:  # botocore NoSuchKey
            if getattr(error, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise FileNotFoundError(key) from error
            raise

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=self._key(key))  # type: ignore[attr-defined]
            return True
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=self._key(key))  # type: ignore[attr-defined]


def storage_from_environment(local_root: Path, environ: dict[str, str] | None = None) -> ObjectStorage:
    env = environ if environ is not None else dict(os.environ)
    if env.get("STUDIO_STORAGE_BACKEND", "local") == "s3":
        missing = [n for n in ("STUDIO_S3_BUCKET",) if not env.get(n)]
        if missing:
            raise RuntimeError("S3 storage selected but missing: " + ", ".join(missing))
        return S3ObjectStorage(bucket=env["STUDIO_S3_BUCKET"], endpoint_url=env.get("STUDIO_S3_ENDPOINT") or None,
                               access_key=env.get("STUDIO_S3_ACCESS_KEY"), secret_key=env.get("STUDIO_S3_SECRET_KEY"),
                               region=env.get("STUDIO_S3_REGION", "us-east-1"), prefix=env.get("STUDIO_S3_PREFIX", "studio"))
    return LocalObjectStorage(local_root)
