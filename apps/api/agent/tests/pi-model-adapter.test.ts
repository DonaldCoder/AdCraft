import { describe, expect, it } from "vitest";

import type { AgentRunRequest } from "../src/generated/agent-runtime.js";
import {
  AgentEventProjection,
  acceptedStructuredValue,
  agentRuntimeAuditForRequest,
  promptAuditForRequest,
  structuredToolParameters,
  toolChoiceForRequest,
  toolsForRequest,
} from "../src/pi-model-adapter.js";
import type { AgentCredentialSnapshot } from "../src/python-internal-client.js";

const envelope = {
  protocol_version: "1",
  contract_digest: "a".repeat(64),
  context_snapshot_id: "ctx_adapter",
  agent_name: "video_agent",
  deadline_at: "2026-07-24T12:10:00Z",
} as const;

const credential: AgentCredentialSnapshot = {
  protocol_version: "1",
  source_kind: "provider",
  provider: "OpenAI Compatible",
  model_ref: "openai_compatible:actual-character-model",
  model_id: "actual-character-model",
  model_policy_id: "video_agent.character_expert_brief.v1",
  base_url: "https://llm.example/v1",
  api_key: "private-key",
  trace_mode: "disabled",
  supports_tool_calls: true,
  supports_strict_structured_output: false,
  supports_streaming: false,
  supports_streamed_tool_calls: false,
  supports_reasoning_controls: false,
  execution_policy: {
    model_ref: "openai_compatible:actual-character-model",
    operation: "character_expert_brief",
    operation_class: "proposal",
    thinking_format: "none",
    reasoning_control: "none",
    reasoning_mode: "low",
    enable_thinking: false,
    thinking_budget_tokens: null,
    reasoning_effort: null,
    structured_transport: "non_streaming_tool_call",
    supports_tool_calls: true,
    supports_streamed_tool_calls: false,
    deadline_seconds: 5,
    primary_timeout_seconds: 4,
    recovery_timeout_seconds: 0,
    persistence_reserve_seconds: 1,
    max_model_submissions: 1,
    recovery_mode: "none",
    max_output_tokens: 32,
    transport_retry_limit: 0,
    structured_repair_limit: 0,
  },
};

describe("Pi model adapter", () => {
  it("captures asynchronous event projection failures without an unhandled rejection", async () => {
    let aborted = false;
    const projection = new AgentEventProjection(() => {
      aborted = true;
    });

    projection.add(Promise.reject(new Error("agent_run_budget_exceeded")));

    await expect(projection.settle()).rejects.toThrow(
      "agent_run_budget_exceeded",
    );
    expect(aborted).toBe(true);
  });

  it("unwraps the normalized business value from an accepted submission", () => {
    expect(
      acceptedStructuredValue({
        accepted: true,
        normalized_result_id: "normalized-one",
        value: {
          intent: "workflow_creation",
          should_start_workflow: true,
        },
        repair_allowed: false,
      }),
    ).toEqual({
      intent: "workflow_creation",
      should_start_workflow: true,
    });
  });

  it("limits every operation to structured result submission", () => {
    const request = {
      ...envelope,
      run_id: "arun_revision",
      request_id: "req_revision",
      operation: "character_expert_brief",
      model_policy_id: "video_agent.character_expert_brief.v1",
      contract_name: "V2CharacterExpertPlan",
      context: {
        context_kind: "character_expert",
        frozen_facts: {},
        user_input: "Refine only the selected Character.",
      },
    } satisfies AgentRunRequest;

    expect(toolsForRequest(request)).toEqual(["submit_structured_result"]);
    expect(toolChoiceForRequest(request)).toEqual({
      type: "function",
      function: { name: "submit_structured_result" },
    });
    expect(() =>
      toolsForRequest({ ...request, operation: "targeted_revision" }),
    ).toThrow("agent_operation_not_allowed");
  });

  it("uses the requested contract schema for structured submission", () => {
    const request = {
      ...envelope,
      run_id: "arun_contract",
      request_id: "req_contract",
      operation: "workflow_creation",
      model_policy_id: "video_agent.workflow_creation.v1",
      contract_name: "FrontDeskIntentOutput",
      context: {
        context_kind: "front_desk_intent",
        frozen_facts: {},
        user_input: "Create an ad.",
      },
      contract_schema: {
        type: "object",
        properties: {
          intent: { type: "string" },
          reply: { type: "string" },
        },
        required: ["intent", "reply"],
        additionalProperties: false,
      },
      credential_ref: "llm-default",
    } satisfies AgentRunRequest;

    expect(structuredToolParameters(request)).toMatchObject({
      type: "object",
      required: ["intent", "reply"],
      additionalProperties: false,
    });
  });

  it("records the resolved planning prompt identity in terminal audit", () => {
    const request = {
      ...envelope,
      run_id: "arun_audit",
      request_id: "req_audit",
      operation: "workflow_creation",
      model_policy_id: "video_agent.workflow_creation.v1",
      contract_name: "FrontDeskIntentOutput",
      context: {
        context_kind: "front_desk_intent",
        frozen_facts: {},
        user_input: "Create an ad.",
      },
    } satisfies AgentRunRequest;

    expect(promptAuditForRequest(request)).toMatchObject({
      prompt_id: "adcraft.video_agent.workflow_creation.v1",
      prompt_version: "1",
      prompt_digest: expect.stringMatching(/^[a-f0-9]{64}$/),
    });
  });

  it("records the model policy and actual provider call identity", () => {
    const request = {
      ...envelope,
      run_id: "arun_model_audit",
      request_id: "req_model_audit",
      operation: "character_expert_brief",
      model_policy_id: "video_agent.character_expert_brief.v1",
      contract_name: "V2CharacterExpertPlan",
      context: {
        context_kind: "character_expert",
        frozen_facts: {},
        user_input: "Create a Character brief.",
      },
    } satisfies AgentRunRequest;

    const audit = agentRuntimeAuditForRequest(request, credential, [
        {
          skill_id: "video_agent_character_design",
          version: "1",
          sha256: "a".repeat(64),
          content: "private skill content",
        },
      ], 2);

    expect(audit).toMatchObject({
      provider: "OpenAI Compatible",
      model_id: "actual-character-model",
      model_policy_id: "video_agent.character_expert_brief.v1",
      prompt_id: "adcraft.video_agent.character_expert_brief.v1",
      structured_attempts: 2,
      repair_stage: "repair",
      skills: [
        {
          skill_id: "video_agent_character_design",
          version: "1",
          sha256: "a".repeat(64),
        },
      ],
    });
    expect(JSON.stringify(audit)).not.toContain("private-key");
    expect(JSON.stringify(audit)).not.toContain("private skill content");
  });
});
