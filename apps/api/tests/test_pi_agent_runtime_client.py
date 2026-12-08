"""Agent runtime client handling of contract-digest mismatches."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace

import httpx
import pytest

from app.services.agent_canvas_continuation_worker import (
    AgentCanvasContinuationWorker,
)
from app.services.agent_canvas_prompt_preparation_worker import (
    AgentCanvasPromptPreparationWorker,
)
from app.services.agent_runtime_recovery import (
    RUNTIME_CONTRACT_FAILURE_MESSAGE,
    recoverable_runtime_outage,
    require_agent_runtime_ready,
)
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
    assert error.details["failure_boundary"] == "runtime_contract"
    assert error.details["expected_contract_digest"] == expected.contract_digest
    assert error.details["received_contract_digest"] == stale_contract
    assert error.details["retryable"] is False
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


def _runtime_settings() -> SimpleNamespace:
    return SimpleNamespace(
        agent_runtime_base_url="http://agent.test",
        agent_runtime_internal_token="token",
        agent_runtime_protocol_version="1",
    )


def test_require_agent_runtime_ready_preserves_health_contract_mismatch() -> None:
    expected = V2AgentRuntimeManifestService().expected()
    stale_contract = "0" * 64 if expected.contract_digest != "0" * 64 else "1" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_health_payload(contract_digest=stale_contract))

    with pytest.raises(PiAgentRuntimeError) as raised:
        require_agent_runtime_ready(
            _runtime_settings(),  # type: ignore[arg-type]
            transport=httpx.MockTransport(handler),
        )

    error = raised.value
    assert error.code == "agent_protocol_mismatch"
    assert error.retryable is False
    assert CONTRACT_MISMATCH_HINT in error.message
    assert error.details["failure_boundary"] == "runtime_contract"
    assert error.details["expected_contract_digest"] == expected.contract_digest
    assert error.details["received_contract_digest"] == stale_contract
    assert error.details["hint"] == CONTRACT_MISMATCH_HINT
    assert error.details["mismatched_fields"] == {
        "contract_digest": {
            "expected": expected.contract_digest,
            "actual": stale_contract,
        }
    }
    assert recoverable_runtime_outage(error) is False


def test_continuation_worker_maps_health_contract_mismatch_to_clear_message() -> None:
    expected = V2AgentRuntimeManifestService().expected()
    stale_contract = "0" * 64 if expected.contract_digest != "0" * 64 else "1" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_health_payload(contract_digest=stale_contract))

    delivery = SimpleNamespace(
        continuation_id="cont_test",
        continuation_turn_id="turn_test",
        workflow_id="wf_test",
        operation="next_action",
        envelope_id="env_test",
        lease_generation=1,
        attempt_count=0,
        max_attempts=3,
        runtime_wait_started_at=None,
        runtime_wait_count=0,
    )
    failed_records: list[dict[str, object]] = []
    retried_records: list[dict[str, object]] = []
    turn_failures: list[tuple[str, str, str, bool]] = []

    class _FakeOutbox:
        def claim_due(self, **_: object) -> list[object]:
            return [delivery]

        def assert_owned(self, *_: object, **__: object) -> None:
            return None

        def renew_lease(self, *_: object, **__: object) -> None:
            return None

        def fail(self, continuation_id: str, **kwargs: object) -> None:
            failed_records.append({"continuation_id": continuation_id, **kwargs})

        def schedule_retry(self, continuation_id: str, **kwargs: object) -> None:
            retried_records.append({"continuation_id": continuation_id, **kwargs})

        def defer_for_runtime(self, continuation_id: str, **kwargs: object) -> None:
            retried_records.append({"continuation_id": continuation_id, **kwargs})

    worker = AgentCanvasContinuationWorker(
        _FakeOutbox(),  # type: ignore[arg-type]
        next_action=lambda *_: pytest.fail("next_action must not run after health mismatch"),
        capability_command=lambda *_: pytest.fail("capability_command must not run"),
        worker_id="worker-test",
        fail_turn=lambda turn_id, code, message, retryable: turn_failures.append(
            (turn_id, code, message, retryable)
        ),
        runtime_ready=lambda: require_agent_runtime_ready(
            _runtime_settings(),  # type: ignore[arg-type]
            transport=httpx.MockTransport(handler),
        ),
    )

    cycle = worker.run_once()

    assert cycle.claimed == 1
    assert cycle.failed == 1
    assert cycle.retried == 0
    assert retried_records == []
    assert len(failed_records) == 1
    assert failed_records[0]["error_code"] == "agent_protocol_mismatch"
    assert failed_records[0]["error_message"] == RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert "npm" not in str(failed_records[0]["error_message"]).lower()
    assert "digest" not in str(failed_records[0]["error_message"]).lower()
    assert turn_failures == [
        ("turn_test", "agent_protocol_mismatch", RUNTIME_CONTRACT_FAILURE_MESSAGE, False)
    ]


def test_prompt_preparation_worker_maps_health_contract_mismatch_to_clear_message() -> None:
    expected = V2AgentRuntimeManifestService().expected()
    stale_contract = "0" * 64 if expected.contract_digest != "0" * 64 else "1" * 64

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_health_payload(contract_digest=stale_contract))

    dispatch = SimpleNamespace(
        dispatch_id="ppd_test",
        workflow_id="wf_test",
        node_id="character-generation",
        status="leased",
        lease_generation=1,
        attempt_no=1,
        max_attempts=3,
        node_revision=1,
        operation_id="op_test",
        context_json=None,
        context_digest=None,
        source_snapshot=None,
        runtime_wait_started_at=None,
        runtime_wait_count=0,
    )
    claimed_once = False
    failed_records: list[dict[str, object]] = []
    retried_records: list[dict[str, object]] = []

    class _FakeDispatches:
        def claim_due_with_terminalized(self, **_: object) -> tuple[list[object], list[object]]:
            nonlocal claimed_once
            if claimed_once:
                return [], []
            claimed_once = True
            return [dispatch], []

        def assert_current_snapshot(self, *_: object, **__: object) -> None:
            return None

        def assert_owned(self, *_: object, **__: object) -> None:
            return None

        def renew_lease(self, *_: object, **__: object) -> None:
            return None

        def get(self, _: str) -> object:
            return dispatch

        def fail(self, dispatch_id: str, **kwargs: object) -> object:
            record = {"dispatch_id": dispatch_id, **kwargs}
            failed_records.append(record)
            return SimpleNamespace(status="failed", **record)

        def schedule_retry(self, dispatch_id: str, **kwargs: object) -> None:
            retried_records.append({"dispatch_id": dispatch_id, **kwargs})

        def defer_for_runtime(self, *_: object, **kwargs: object) -> None:
            retried_records.append(dict(kwargs))

    worker = AgentCanvasPromptPreparationWorker(
        _FakeDispatches(),  # type: ignore[arg-type]
        prepare=lambda *_: pytest.fail("prepare must not run after health mismatch"),
        worker_id="worker-test",
        runtime_ready=lambda: require_agent_runtime_ready(
            _runtime_settings(),  # type: ignore[arg-type]
            transport=httpx.MockTransport(handler),
        ),
    )

    cycle = worker.run_once()

    assert cycle.claimed == 1
    assert cycle.failed == 1
    assert cycle.retried == 0
    assert retried_records == []
    assert len(failed_records) == 1
    assert failed_records[0]["error_code"] == "agent_protocol_mismatch"
    assert failed_records[0]["error_message"] == RUNTIME_CONTRACT_FAILURE_MESSAGE
    assert "npm" not in str(failed_records[0]["error_message"]).lower()
    assert "digest" not in str(failed_records[0]["error_message"]).lower()
