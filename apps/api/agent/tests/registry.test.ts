import { describe, expect, it } from "vitest";

import { AGENT_CAPABILITY_CONTRACT } from "../src/generated/agent-capabilities.js";
import {
  getAgentDefinition,
  getOperationDescriptor,
  listOperationDescriptors,
  listAgentDefinitions,
  toolsForOperation,
} from "../src/registry.js";

describe("immutable agent registry", () => {
  it("registers a single video agent without final composition", () => {
    const names = listAgentDefinitions().map((definition) => definition.name);

    expect(names).toEqual(["video_agent"]);
    expect(names).not.toContain("final_composition");
    expect(() =>
      getAgentDefinition("front_desk" as unknown as "video_agent"),
    ).toThrow("agent_registry_entry_not_found");
  });

  it("never allows handoffs from the agent or any operation", () => {
    expect(getAgentDefinition("video_agent").max_handoffs).toBe(0);
    expect(
      listOperationDescriptors().every((descriptor) => descriptor.max_handoffs === 0),
    ).toBe(true);
  });

  it("mirrors the generated capability contract exactly", () => {
    const [source] = AGENT_CAPABILITY_CONTRACT.agents;
    const definition = getAgentDefinition("video_agent");

    expect(definition.operations).toEqual(source.operations);
    expect(listOperationDescriptors().map((descriptor) => descriptor.operation)).toEqual(
      source.operations,
    );
  });

  it("declares operation-scoped capabilities and a single required skill", () => {
    const descriptor = getOperationDescriptor("character_prompt");

    expect(descriptor.agent_name).toBe("video_agent");
    expect(descriptor.capability_id).toBe("character_design");
    expect(descriptor.required_skill).toBe("video_agent_character_design");
    expect(descriptor.allowed_tools).toEqual(["submit_structured_result"]);
    expect(descriptor.max_skill_context_bytes).toBeGreaterThan(0);

    const options = getOperationDescriptor("propose_scene_options");
    expect(options.capability_id).toBe("scene_design");
    expect(options.context_contract_name).toBe("CapabilityInvocationContextV2");
    expect(options.validation_profile).toBe("proposal_candidate_count_v1");

    expect(getOperationDescriptor("workflow_conversation").required_skill).toBeNull();
    expect(() => getOperationDescriptor("final_composition")).toThrow(
      "agent_operation_not_allowed",
    );
  });

  it("enumerates every operation descriptor without media or final-composition tools", () => {
    const descriptors = listOperationDescriptors();
    const registeredOperationCount = listAgentDefinitions().reduce(
      (total, definition) => total + definition.operations.length,
      0,
    );

    expect(descriptors).toHaveLength(registeredOperationCount);
    expect(
      descriptors.some((descriptor) => descriptor.operation === "final_composition"),
    ).toBe(false);
    expect(
      descriptors.flatMap((descriptor) => descriptor.allowed_tools),
    ).not.toContain("start_final_composition_render");
    expect(
      descriptors.filter((descriptor) => descriptor.operation === "free_video"),
    ).toHaveLength(1);
  });

  it("exposes only structured result submission as a tool", () => {
    for (const descriptor of listOperationDescriptors()) {
      expect(toolsForOperation(descriptor.operation)).toEqual([
        "submit_structured_result",
      ]);
    }
    expect(() => toolsForOperation("targeted_revision")).toThrow(
      "agent_operation_not_allowed",
    );
  });
});
