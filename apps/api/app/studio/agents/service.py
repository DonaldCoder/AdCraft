"""Process-wide dependencies shared by API-triggered code and the Temporal worker."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.persistence.database import create_v2_database
from app.studio.agents.gateway import LlmGateway


def make_sessions(settings: Settings) -> Callable[[], contextlib.AbstractContextManager[Session]]:
    database = create_v2_database(settings.media_data_dir)

    @contextlib.contextmanager
    def sessions() -> Iterator[Session]:
        with database.session_factory() as session:
            with session.begin():
                yield session

    return sessions


@dataclass
class Deps:
    sessions: Callable[[], contextlib.AbstractContextManager[Session]]
    gateway: LlmGateway = field(default_factory=LlmGateway)
    environ: dict[str, str] = field(default_factory=lambda: dict(os.environ))


_deps: Deps | None = None


def configure(deps: Deps) -> None:
    global _deps
    _deps = deps


def get_deps() -> Deps:
    if _deps is None:
        raise RuntimeError("Studio worker dependencies are not configured")
    return _deps
