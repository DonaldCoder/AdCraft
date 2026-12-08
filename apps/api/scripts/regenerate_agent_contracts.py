"""Regenerate all Pi Agent contract and manifest files in dependency order."""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
AGENT_DIR = API_DIR / "agent"
GENERATED_DIR = AGENT_DIR / "src" / "generated"

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.cli.generate_agent_contracts import generate_agent_contracts  # noqa: E402


def regenerate_all_agent_contracts(
    *,
    generated_dir: Path = GENERATED_DIR,
    agent_dir: Path = AGENT_DIR,
    contract_generator: Callable[[Path], tuple[Path, Path]] = generate_agent_contracts,
    command_runner: Callable[..., object] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[Path, Path, Path, Path]:
    """Generate schema and TS types first, then capabilities and runtime manifest."""

    schema_path, typescript_path = contract_generator(generated_dir)

    npm_executable = which("npm")
    if npm_executable is None:
        raise RuntimeError(
            "npm was not found on PATH; cannot regenerate agent-capabilities.ts "
            "and runtime-manifest.json."
        )

    command_runner(
        [npm_executable, "run", "generate:manifest"],
        cwd=agent_dir,
        check=True,
    )

    capabilities_path = generated_dir / "agent-capabilities.ts"
    manifest_path = generated_dir / "runtime-manifest.json"
    return schema_path, typescript_path, capabilities_path, manifest_path


def main() -> int:
    outputs = regenerate_all_agent_contracts()
    repo_root = API_DIR.parents[1]
    for path in outputs:
        try:
            display = path.relative_to(repo_root)
        except ValueError:
            display = path
        print(f"Regenerated {display}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
