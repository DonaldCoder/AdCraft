"""Guard that the committed agent runtime contracts match the Pydantic models."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.cli.generate_agent_contracts import generate_agent_contracts

GENERATED_DIR = Path(__file__).resolve().parents[1] / "agent" / "src" / "generated"
REGENERATE_HINT = (
    "is out of date with the Python Pydantic models. From apps/api, run "
    "`python -m app.cli.generate_agent_contracts`, then run `npm run generate:manifest` "
    "in apps/api/agent, and commit the results."
)


@pytest.mark.parametrize("file_name", ["agent-runtime.schema.json", "agent-runtime.ts"])
def test_committed_agent_contract_matches_generator(tmp_path: Path, file_name: str) -> None:
    generate_agent_contracts(tmp_path)

    expected = (tmp_path / file_name).read_bytes()
    committed = (GENERATED_DIR / file_name).read_bytes()

    assert committed == expected, f"apps/api/agent/src/generated/{file_name} {REGENERATE_HINT}"
