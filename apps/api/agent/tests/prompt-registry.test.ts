import { createHash } from "node:crypto";
import { describe, expect, it } from "vitest";

import {
  getPromptDescriptor,
  isPlanningOperation,
  listPromptDescriptors,
} from "../src/prompts/registry.js";
import { getAgentDefinition, listOperationDescriptors } from "../src/registry.js";

describe("versioned planning prompt registry", () => {
  it("registers every agent operation exactly once under the video agent", () => {
    const descriptors = listPromptDescriptors();
    const operations = descriptors.map(({ operation }) => operation);

    expect(new Set(operations).size).toBe(operations.length);
    expect(operations).toEqual(getAgentDefinition("video_agent").operations);
    for (const operation of listOperationDescriptors()) {
      const descriptor = getPromptDescriptor(
        operation.operation,
        operation.result_contract_name,
      );
      expect(isPlanningOperation(operation.operation)).toBe(true);
      expect(descriptor.agent_name).toBe("video_agent");
      expect(descriptor.contract_name).toBe(operation.result_contract_name);
    }
    expect(isPlanningOperation("expert_brief_planner")).toBe(false);
  });

  it("computes stable digests from complete operation prompts", () => {
    for (const descriptor of listPromptDescriptors()) {
      expect(descriptor.prompt_id).toBe(
        `adcraft.video_agent.${descriptor.operation}.v1`,
      );
      expect(descriptor.prompt_version).toBe("1");
      expect(descriptor.system_prompt.length).toBeGreaterThan(300);
      expect(descriptor.system_prompt).toContain(
        `Return exactly the ${descriptor.contract_name} contract`,
      );
      expect(descriptor.prompt_digest).toBe(
        createHash("sha256")
          .update(descriptor.system_prompt, "utf8")
          .digest("hex"),
      );
    }
  });

  it("accepts concrete contract variants and re-digests the specialized prompt", () => {
    const family = getPromptDescriptor("character_prompt", "V2CharacterPromptPlan");
    const concrete = getPromptDescriptor(
      "character_prompt",
      "V2CharacterThreeViewPromptPlan",
    );

    expect(concrete.contract_name).toBe("V2CharacterThreeViewPromptPlan");
    expect(concrete.system_prompt).toContain(
      "Return exactly the V2CharacterThreeViewPromptPlan contract",
    );
    expect(concrete.prompt_id).toBe(family.prompt_id);
    expect(concrete.prompt_digest).not.toBe(family.prompt_digest);
    expect(concrete.prompt_digest).toBe(
      createHash("sha256").update(concrete.system_prompt, "utf8").digest("hex"),
    );
  });

  it("rejects unknown or contract-mismatched planning descriptors", () => {
    expect(() =>
      getPromptDescriptor("workflow_creation", "WrongContract"),
    ).toThrow("agent_prompt_contract_mismatch");
    expect(() =>
      getPromptDescriptor("character_prompt", "V2SceneMainPromptPlan"),
    ).toThrow("agent_prompt_contract_mismatch");
    expect(() => getPromptDescriptor("missing_operation", "Missing")).toThrow(
      "agent_prompt_not_found",
    );
  });
});
