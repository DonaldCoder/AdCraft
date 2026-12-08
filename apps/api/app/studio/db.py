"""Studio database selection (SQLite by default, PostgreSQL via STUDIO_DATABASE_URL) and dialect-aware write guards."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.persistence.database import V2Database, create_v2_database

VERSIONS_DIR = Path(__file__).resolve().parents[2] / "alembic" / "versions"
STUDIO_MIGRATIONS = (
    "20261201_01_studio_foundation",
    "20261202_01_studio_agents",
    "20261203_01_studio_shots",
    "20261204_01_studio_generation",
    "20261205_01_studio_delivery",
    "20261209_01_studio_asset_production_v2",
)


def studio_database_url() -> str | None:
    return os.getenv("STUDIO_DATABASE_URL") or None


_BOOTSTRAPPED: set[str] = set()


def create_studio_database(data_dir: Path) -> V2Database:
    url = studio_database_url()
    if url is None:
        return create_v2_database(data_dir)
    engine = create_engine(url, future=True, pool_pre_ping=True, pool_size=10, max_overflow=20)
    if url not in _BOOTSTRAPPED:
        bootstrap_studio_schema(engine)
        _BOOTSTRAPPED.add(url)
    return V2Database(engine=engine, session_factory=sessionmaker(bind=engine, class_=Session, expire_on_commit=False))


def lock_row(statement: Any, engine_dialect: str) -> Any:
    """SELECT ... FOR UPDATE where the database supports row locks (SQLite serialises writers instead)."""

    return statement.with_for_update() if engine_dialect == "postgresql" else statement


def install_guards(connection: Any, *, immutable: dict[str, tuple[str, ...]] | None = None, append_only: tuple[str, ...] = ()) -> None:
    """Create the immutability / append-only triggers for the current dialect."""

    dialect = connection.dialect.name
    for table, columns in (immutable or {}).items():
        if dialect == "postgresql":
            guard = " OR ".join(f"OLD.{c} IS DISTINCT FROM NEW.{c}" for c in columns)
            connection.execute(text(
                f"CREATE OR REPLACE FUNCTION fn_{table}_immutable() RETURNS trigger AS $$ BEGIN "
                f"IF {guard} THEN RAISE EXCEPTION 'STUDIO_IMMUTABLE'; END IF; RETURN NEW; END; $$ LANGUAGE plpgsql"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION fn_{table}_immutable()"))
            connection.execute(text(
                f"CREATE OR REPLACE FUNCTION fn_{table}_nodelete() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'STUDIO_IMMUTABLE'; END; $$ LANGUAGE plpgsql"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION fn_{table}_nodelete()"))
        else:
            guard = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
            connection.execute(text(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} WHEN {guard} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END"))
    for table in append_only:
        if dialect == "postgresql":
            connection.execute(text(
                f"CREATE OR REPLACE FUNCTION fn_{table}_append_only() RETURNS trigger AS $$ BEGIN RAISE EXCEPTION 'STUDIO_APPEND_ONLY'; END; $$ LANGUAGE plpgsql"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_noupdate BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION fn_{table}_append_only()"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION fn_{table}_append_only()"))
        else:
            connection.execute(text(f"CREATE TRIGGER trg_{table}_noupdate BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END"))
            connection.execute(text(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_APPEND_ONLY'); END"))


def _migration(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"studio_mig_{name}", VERSIONS_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def bootstrap_studio_schema(engine: Engine) -> None:
    """Create every Studio table and its guards on a fresh PostgreSQL database (idempotent via checkfirst)."""

    from app.studio import models

    tables = [t for name, t in models.Base.metadata.tables.items() if name.startswith("studio_")]
    with engine.begin() as connection:
        existing = set(inspect(connection).get_table_names())
        fresh = [t for t in tables if t.name not in existing]
        models.Base.metadata.create_all(connection, tables=fresh)
        for name in STUDIO_MIGRATIONS:
            module = _migration(name)
            immutable = {k: v for k, v in getattr(module, "IMMUTABLE", {}).items() if k in {t.name for t in fresh}}
            append_only = tuple(t for t in getattr(module, "APPEND_ONLY", ()) if t in {x.name for x in fresh})
            install_guards(connection, immutable=immutable, append_only=append_only)


if __name__ == "__main__":
    url = studio_database_url()
    if url is None:
        raise SystemExit("STUDIO_DATABASE_URL is not set; SQLite deployments use `alembic upgrade head`.")
    bootstrap_studio_schema(create_engine(url, future=True))
    print("Studio schema ready.")
