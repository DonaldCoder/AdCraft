"""Agent runtime client handling of contract-digest mismatches."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace

import httpx
import pytest

from app.services.pi_agent_runtime_client import (
    CONTRACT_MISMATCH_HINT,
    PiAgentRuntimeClient,
    PiAgentRuntimeError,
)


def _request() -> SimpleNamespace:
    return SimpleNamespace(
        protocol_version="1",
        run_id="arun_test",
        agent_name="test_agent",
        operation="test_operation",
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=30),
        presentation_channel=None,
        model_dump_json=lambda: '{"run_id": "arun_test"}',
    )


def _client(handler) -> PiAgentRuntimeClient:
    return PiAgentRuntimeClient(
        base_url="http://agent.test",
        internal_token="token",
        transport=httpx.MockTransport(handler),
    )


def test_contract_mismatch_surfaces_digests_and_hint(caplog: pytest.LogCaptureFixture) -> None:
    expected = "a" * 64
    received = "b" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={
                "code": "agent_contract_mismatch",
                "expected_contract_digest": expected,
                "received_contract_digest": received,
                "hint": "ignored runtime text",
            },
        )

    client = _client(handler)
    with caplog.at_level(logging.ERROR), pytest.raises(PiAgentRuntimeError) as raised:
        client.run(_request())  # type: ignore[arg-type]

    error = raised.value
    assert error.code == "agent_protocol_mismatch"
    assert error.retryable is False
    assert "npm run generate:manifest" in error.message
    assert error.details["expected_contract_digest"] == expected
    assert error.details["received_contract_digest"] == received
    assert error.details["hint"] == CONTRACT_MISMATCH_HINT
    assert error.details["failure_boundary"] == "runtime_contract"
    assert expected in caplog.text and received in caplog.text
    assert "npm run generate:manifest" in caplog.text


def test_contract_mismatch_drops_malformed_digests() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={
                "code": "agent_contract_mismatch",
                "expected_contract_digest": "<script>",
                "received_contract_digest": 42,
            },
        )

    with pytest.raises(PiAgentRuntimeError) as raised:
        _client(handler).run(_request())  # type: ignore[arg-type]

    assert raised.value.details["expected_contract_digest"] is None
    assert raised.value.details["received_contract_digest"] is None
