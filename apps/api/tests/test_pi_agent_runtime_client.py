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
from app.services.v2_agent_runtime_manifest import V2AgentRuntimeManifestService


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


def _health_payload(**overrides: object) -> dict[str, object]:
    expected = V2AgentRuntimeManifestService().expected().model_dump(mode="python")
    return {
        **expected,
        "status": "ready",
        "mode": "real",
        "pi_version": "0.1.0",
        "active_runs": 0,
        **overrides,
    }


def test_health_manifest_mismatch_surfaces_differing_fields_and_hint(
    caplog: pytest.LogCaptureFixture,
) -> None:
    expected = V2AgentRuntimeManifestService().expected()
    stale_contract = "0" * 64 if expected.contract_digest != "0" * 64 else "1" * 64
    stale_prompt = "f" * 64 if expected.prompt_digest != "f" * 64 else "e" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_health_payload(
                contract_digest=stale_contract,
                prompt_digest=stale_prompt,
            ),
        )

    client = _client(handler)
    with caplog.at_level(logging.ERROR), pytest.raises(PiAgentRuntimeError) as raised:
        client.health()

    error = raised.value
    assert error.code == "agent_protocol_mismatch"
    assert error.retryable is False
    assert "contract_digest" in error.message
    assert "prompt_digest" in error.message
    assert CONTRACT_MISMATCH_HINT in error.message
    assert error.details["hint"] == CONTRACT_MISMATCH_HINT
    assert error.details["failure_boundary"] == "runtime_readiness"
    assert error.details["terminal_code"] == "agent_protocol_mismatch"
    assert error.details["mismatched_fields"] == {
        "contract_digest": {
            "expected": expected.contract_digest,
            "actual": stale_contract,
        },
        "prompt_digest": {
            "expected": expected.prompt_digest,
            "actual": stale_prompt,
        },
    }
    assert "contract_digest" in caplog.text
    assert expected.contract_digest in caplog.text
    assert stale_contract in caplog.text
    assert "prompt_digest" in caplog.text
    assert expected.prompt_digest in caplog.text
    assert stale_prompt in caplog.text
    assert "capability_digest" not in caplog.text
    assert "skill_digest" not in caplog.text
    assert "npm run generate:manifest" in caplog.text


def test_health_manifest_match_returns_health() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_health_payload())

    health = _client(handler).health()
    expected = V2AgentRuntimeManifestService().expected()
    assert health.contract_digest == expected.contract_digest
    assert health.status == "ready"
