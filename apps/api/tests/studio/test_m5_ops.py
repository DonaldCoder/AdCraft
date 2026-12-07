"""Backup / restore round trip on a real SQLite file and local object storage."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "studio_backup.py"


@pytest.fixture
def backup_module(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("studio_backup", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["studio_backup"] = module
    spec.loader.exec_module(module)
    data = tmp_path / "data"
    (data / "v2").mkdir(parents=True)
    (data / "studio" / "studio" / "deliveries").mkdir(parents=True)
    (data / "studio" / "studio" / "deliveries" / "final.mp4").write_bytes(b"final-bytes")
    with sqlite3.connect(data / "v2" / "adcraft.sqlite3") as conn:
        conn.execute("CREATE TABLE t(x TEXT)")
        conn.execute("INSERT INTO t VALUES ('kept')")
    monkeypatch.delenv("STUDIO_DATABASE_URL", raising=False)
    monkeypatch.setenv("MEDIA_DATA_DIR", str(data))
    return module, data


def test_backup_verify_restore_roundtrip(backup_module, tmp_path):
    module, data = backup_module
    out = tmp_path / "bk"
    manifest = module.backup(out)
    assert manifest["database"]["kind"] == "sqlite" and "studio/deliveries/final.mp4" in manifest["files"]
    assert module.verify(out) == []
    (data / "v2" / "adcraft.sqlite3").unlink()
    (data / "studio" / "studio" / "deliveries" / "final.mp4").unlink()
    module.restore(out, force=False)
    with sqlite3.connect(data / "v2" / "adcraft.sqlite3") as conn:
        assert conn.execute("SELECT x FROM t").fetchone()[0] == "kept"
    assert (data / "studio" / "studio" / "deliveries" / "final.mp4").read_bytes() == b"final-bytes"


def test_damaged_backup_is_refused_and_existing_db_is_not_overwritten(backup_module, tmp_path):
    module, data = backup_module
    out = tmp_path / "bk"
    module.backup(out)
    with pytest.raises(SystemExit):
        module.restore(out, force=False)  # target exists
    (out / "objects" / "studio" / "deliveries" / "final.mp4").write_bytes(b"tampered")
    assert any("hash mismatch" in p for p in module.verify(out))
    with pytest.raises(SystemExit):
        module.restore(out, force=True)
