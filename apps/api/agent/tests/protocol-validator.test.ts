import { describe, expect, it } from "vitest";

import type { AgentRunRequest } from "../src/generated/agent-runtime.js";
import { validateAgentRunRequest } from "../src/protocol-validator.js";

const request: AgentRunRequest = {
  protocol_version: "1",
  run_id: "arun_protocol",
  request_id: "req_protocol",
  contract_digest: "a".repeat(64),
  context_snapshot_id: "ctx_protocol",
  agent_name: "video_agent",
  operation: "workflow_creation",
  deadline_at: "2026-07-24T12:10:00Z",
  model_policy_id: "video_agent.workflow_creation.v1",
  context: {
    context_kind: "front_desk_intent",
    frozen_facts: {},
    user_input: "Create a product launch workflow.",
  },
  policy: {
    max_turns: 4,
    max_tool_calls: 4,
    max_handoffs: 0,
    timeout_seconds: 2,
    max_input_bytes: 4096,
    max_output_bytes: 4096,
    max_event_bytes: 4096,
  },
  credential_ref: "llm-default",
};

describe("AgentRunRequest protocol validation", () => {
  it("accepts the complete generated envelope", () => {
    expect(validateAgentRunRequest(structuredClone(request))).toEqual(request);
  });

  it.each([
    ["unknown field", { ...request, unexpected: true }],
    ["protocol mismatch", { ...request, protocol_version: "2" }],
    ["policy bound", { ...request, policy: { ...request.policy, max_turns: 0 } }],
    ["handoff", { ...request, policy: { ...request.policy, max_handoffs: 1 } }],
    ["agent name", { ...request, agent_name: "front_desk" }],
    [
      "missing nested input",
      { ...request, context: { ...request.context, user_input: undefined } },
    ],
    [
      "unknown nested field",
      { ...request, context: { ...request.context, unexpected: true } },
    ],
  ])("rejects %s", (_name, candidate) => {
    expect(() => validateAgentRunRequest(candidate)).toThrow(
      "agent_protocol_mismatch",
    );
  });

  it("rejects operations outside the registry", () => {
    expect(() =>
      validateAgentRunRequest({ ...structuredClone(request), operation: "final_composition" }),
    ).toThrow("agent_operation_not_allowed");
  });

  it("rejects a context that does not match the operation's contract", () => {
    expect(() =>
      validateAgentRunRequest({
        ...structuredClone(request),
        operation: "conversation_summary",
      }),
    ).toThrow("agent_context_registry_invalid");
  });
});
