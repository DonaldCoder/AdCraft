"""Durable Pi run error mapping for runtime contract mismatches."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.services.durable_pi_run import (
    DurablePiRunResult,
    DurablePiRunService,
    _RUNTIME_CONTRACT_FAILURE_MESSAGE,
    _normalized_runtime_error,
    _safe_terminal_failure_payload,
)
from app.services.pi_agent_runtime_client import (
    CONTRACT_MISMATCH_HINT,
    PiAgentRuntimeClient,
    PiAgentRuntimeError,
)
from app.services.v2_agent_event_projector import safe_agent_transport_audit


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


def test_runtime_contract_mismatch_maps_to_non_technical_non_retryable_error() -> None:
    expected = "a" * 64
    received = "b" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={
                "code": "agent_contract_mismatch",
                "expected_contract_digest": expected,
                "received_contract_digest": received,
            },
        )

    client = PiAgentRuntimeClient(
        base_url="http://agent.test",
        internal_token="token",
        transport=httpx.MockTransport(handler),
    )
    request = _request()
    with pytest.raises(PiAgentRuntimeError) as raised:
        client.run(request)  # type: ignore[arg-type]

    normalized = _normalized_runtime_error(request, raised.value)  # type: ignore[arg-type]

    assert normalized.code == "agent_protocol_mismatch"
    assert normalized.retryable is False
    assert normalized.message == _RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert "retry" not in normalized.message.lower()
    assert "digest" not in normalized.message.lower()
    assert "npm" not in normalized.message.lower()
    assert normalized.details["failure_boundary"] == "runtime_contract"
    assert normalized.details["retryable"] is False
    assert normalized.details["expected_contract_digest"] == expected
    assert normalized.details["received_contract_digest"] == received
    assert normalized.details["hint"] == CONTRACT_MISMATCH_HINT


def test_runtime_contract_boundary_forces_non_retryable_even_when_flagged_retryable() -> None:
    expected = "c" * 64
    received = "d" * 64
    error = PiAgentRuntimeError(
        "agent_protocol_mismatch",
        "Raw internal error",
        retryable=True,
        details={
            "failure_boundary": "runtime_contract",
            "expected_contract_digest": expected,
            "received_contract_digest": received,
            "hint": CONTRACT_MISMATCH_HINT,
            "retryable": True,
        },
    )

    normalized = _normalized_runtime_error(_request(), error)  # type: ignore[arg-type]

    assert normalized.retryable is False
    assert normalized.message == _RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert normalized.details["retryable"] is False
    assert normalized.details["expected_contract_digest"] == expected
    assert normalized.details["received_contract_digest"] == received
    assert normalized.details["hint"] == CONTRACT_MISMATCH_HINT


def test_terminal_payload_and_replay_preserve_runtime_contract_message_and_audit() -> None:
    expected = "e" * 64
    received = "f" * 64
    payload = _safe_terminal_failure_payload(
        {
            "code": "agent_protocol_mismatch",
            "message": "Internal message",
            "retryable": True,
            "audit": {
                "failure_boundary": "runtime_contract",
                "expected_contract_digest": expected,
                "received_contract_digest": received,
                "hint": CONTRACT_MISMATCH_HINT,
            },
        },
        operation="test_operation",
    )

    assert payload["code"] == "agent_protocol_mismatch"
    assert payload["retryable"] is False
    assert payload["message"] == _RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert payload["audit"]["failure_boundary"] == "runtime_contract"
    assert payload["audit"]["retryable"] is False
    assert payload["audit"]["expected_contract_digest"] == expected
    assert payload["audit"]["received_contract_digest"] == received
    assert payload["audit"]["hint"] == CONTRACT_MISMATCH_HINT

    replayed = DurablePiRunResult(
        run_id="arun_test",
        status="failed",
        terminal_payload=payload,
        last_event_seq=1,
        replayed=True,
    )
    with pytest.raises(PiAgentRuntimeError) as raised:
        DurablePiRunService._raise_terminal_error(replayed)

    assert raised.value.code == "agent_protocol_mismatch"
    assert raised.value.retryable is False
    assert raised.value.message == _RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert raised.value.details["expected_contract_digest"] == expected
    assert raised.value.details["received_contract_digest"] == received
    assert raised.value.details["hint"] == CONTRACT_MISMATCH_HINT


def test_non_contract_protocol_mismatch_keeps_generic_message() -> None:
    error = PiAgentRuntimeError(
        "agent_protocol_mismatch",
        "Agent runtime protocol validation failed.",
        retryable=False,
    )

    normalized = _normalized_runtime_error(_request(), error)  # type: ignore[arg-type]

    assert normalized.code == "agent_protocol_mismatch"
    assert normalized.retryable is False
    assert normalized.message == "Agent runtime protocol validation failed."
    assert normalized.details["failure_boundary"] == "runtime_protocol"


def test_safe_agent_transport_audit_bounds_contract_mismatch_fields() -> None:
    audit = safe_agent_transport_audit(
        {
            "failure_boundary": "runtime_contract",
            "expected_contract_digest": "a" * 80,
            "received_contract_digest": None,
            "hint": "x" * 400,
        }
    )

    assert audit["failure_boundary"] == "runtime_contract"
    assert audit["expected_contract_digest"] == "a" * 64
    assert audit["received_contract_digest"] is None
    assert audit["hint"] == "x" * 320
