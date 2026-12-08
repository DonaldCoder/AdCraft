"""Guard that the committed agent runtime contracts match the Pydantic models."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.cli.generate_agent_contracts import generate_agent_contracts
from scripts.regenerate_agent_contracts import AGENT_DIR, regenerate_all_agent_contracts

GENERATED_DIR = Path(__file__).resolve().parents[1] / "agent" / "src" / "generated"
REGENERATE_HINT = (
    "is out of date with the Python Pydantic models. Run "
    "`python apps/api/scripts/regenerate_agent_contracts.py` and commit the results."
)


@pytest.mark.parametrize("file_name", ["agent-runtime.schema.json", "agent-runtime.ts"])
def test_committed_agent_contract_matches_generator(tmp_path: Path, file_name: str) -> None:
    generate_agent_contracts(tmp_path)

    expected = (tmp_path / file_name).read_bytes()
    committed = (GENERATED_DIR / file_name).read_bytes()

    assert committed == expected, f"apps/api/agent/src/generated/{file_name} {REGENERATE_HINT}"


def test_regenerate_all_agent_contracts_runs_python_before_manifest(tmp_path: Path) -> None:
    events: list[object] = []

    def fake_generator(output_dir: Path) -> tuple[Path, Path]:
        events.append(("contracts", output_dir))
        return output_dir / "agent-runtime.schema.json", output_dir / "agent-runtime.ts"

    def fake_runner(cmd: list[str], *, cwd: Path, check: bool) -> None:
        events.append(("command", cmd, cwd, check))

    outputs = regenerate_all_agent_contracts(
        generated_dir=tmp_path,
        agent_dir=AGENT_DIR,
        contract_generator=fake_generator,
        command_runner=fake_runner,
        which=lambda name: f"/usr/bin/{name}",
    )

    assert events == [
        ("contracts", tmp_path),
        ("command", ["/usr/bin/npm", "run", "generate:manifest"], AGENT_DIR, True),
    ]
    assert [path.name for path in outputs] == [
        "agent-runtime.schema.json",
        "agent-runtime.ts",
        "agent-capabilities.ts",
        "runtime-manifest.json",
    ]
