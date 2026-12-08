import { describe, expect, it, vi } from "vitest";

import { PythonInternalClient } from "../src/python-internal-client.js";

describe("PythonInternalClient", () => {
  it("uses internal auth and no-store config retrieval", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          protocol_version: "1",
          source_kind: "provider",
          provider: "OpenAI Compatible",
          model_ref: "openai_compatible:configured-model",
          model_id: "configured-model",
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
            model_ref: "openai_compatible:configured-model",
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
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const client = new PythonInternalClient({
      baseUrl: "http://backend:8000",
      internalToken: "internal-token",
      fetchImpl,
    });

    const snapshot = await client.credential(
      "llm-default",
      "arun_config",
      "video_agent",
      "character_expert_brief",
      "video_agent.character_expert_brief.v1",
      "openai_compatible:configured-model",
    );

    expect(snapshot.model_id).toBe("configured-model");
    expect(snapshot.model_policy_id).toBe(
      "video_agent.character_expert_brief.v1",
    );
    expect(fetchImpl).toHaveBeenCalledWith(
      "http://backend:8000/internal/v1/agent-runtime-config/llm-default?run_id=arun_config&agent_name=video_agent&operation=character_expert_brief&model_policy_id=video_agent.character_expert_brief.v1&model_ref=openai_compatible%3Aconfigured-model",
      expect.objectContaining({
        headers: expect.objectContaining({
          authorization: "Bearer internal-token",
          "cache-control": "no-store",
        }),
      }),
    );
  });

  it("forwards only canonical tool calls", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          protocol_version: "1",
          run_id: "arun_one",
          tool_call_id: "call_one",
          status: "completed",
          result: { accepted: true },
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const client = new PythonInternalClient({
      baseUrl: "http://backend:8000",
      internalToken: "internal-token",
      fetchImpl,
    });

    const result = await client.executeTool({
      protocol_version: "1",
      run_id: "arun_one",
      tool_call_id: "call_one",
      idempotency_key: "idem_one",
      tool_name: "submit_structured_result",
      arguments: {},
    });

    expect(result.status).toBe("completed");
    expect(fetchImpl).toHaveBeenCalledOnce();
  });
});
