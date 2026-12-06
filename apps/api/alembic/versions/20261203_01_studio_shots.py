"""studio m3: scenes, shots, shot packages, reference bundles, compiled prompts

Revision ID: 20261203_01
Revises: 20261202_01
"""

from __future__ import annotations

from alembic import op

import app.studio.models as m

revision = "20261203_01"
down_revision = "20261202_01"
branch_labels = None
depends_on = None

TABLES = ("studio_scenes", "studio_shots", "studio_shot_packages", "studio_reference_bundles", "studio_compiled_prompts")
IMMUTABLE = {
    "studio_shot_packages": ("shot_id", "version_no", "content_json", "content_hash", "source_artifact_ids_json", "created_by"),
    "studio_reference_bundles": ("shot_package_id", "refs_json", "bundle_hash", "created_by"),
    "studio_compiled_prompts": ("shot_package_id", "bundle_hash", "status", "prompt_artifact_id", "checks_json", "compiler_version", "created_by"),
}


def upgrade() -> None:
    bind = op.get_bind()
    for name in TABLES:
        m.Base.metadata.tables[name].create(bind)
    for table, columns in IMMUTABLE.items():
        guard = " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns)
        op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} WHEN {guard} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END")
        op.execute(f"CREATE TRIGGER trg_{table}_nodelete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'STUDIO_IMMUTABLE'); END")


def downgrade() -> None:
    for table in IMMUTABLE:
        for suffix in ("immutable", "nodelete"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_{suffix}")
    for name in reversed(TABLES):
        op.drop_table(name)
