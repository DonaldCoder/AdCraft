import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import {
  canonicalizeAgentCapabilities,
  renderAgentCapabilitiesSource,
} from "../scripts/generate-agent-capabilities.js";
import {
  buildRuntimeManifest,
  serializeRuntimeManifest,
} from "../scripts/generate-runtime-manifest.js";
import { listPromptDescriptors } from "../src/prompts/registry.js";

const agentRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REGENERATE_HINT =
  "is out of date. Run `python apps/api/scripts/regenerate_agent_contracts.py` and commit the results.";

async function readJson(relativePath: string): Promise<unknown> {
  return JSON.parse(await readFile(resolve(agentRoot, relativePath), "utf8"));
}

describe("committed generated artifacts", () => {
  it("src/generated/agent-capabilities.ts matches contracts/agent-capabilities.json", async () => {
    const expected = renderAgentCapabilitiesSource(
      canonicalizeAgentCapabilities(await readJson("contracts/agent-capabilities.json")),
    );
    const committed = await readFile(
      resolve(agentRoot, "src/generated/agent-capabilities.ts"),
      "utf8",
    );

    expect(committed, `src/generated/agent-capabilities.ts ${REGENERATE_HINT}`).toBe(
      expected,
    );
  });

  it("src/generated/runtime-manifest.json matches contracts, prompts, and skills", async () => {
    const packageJson = (await readJson("package.json")) as { version: string };
    const skillManifest = (await readJson("skills/manifest.json")) as {
      version: string;
      skills: ReadonlyArray<{ skill_id: string; path: string; sha256: string }>;
    };
    const expected = serializeRuntimeManifest(
      buildRuntimeManifest({
        runtimeVersion: packageJson.version,
        protocolVersion: "1",
        contract: await readJson("src/generated/agent-runtime.schema.json"),
        capabilities: await readJson("contracts/agent-capabilities.json"),
        prompts: listPromptDescriptors(),
        skills: skillManifest.skills.map((skill) => ({
          ...skill,
          version: skillManifest.version,
        })),
      }),
    );
    const committed = await readFile(
      resolve(agentRoot, "src/generated/runtime-manifest.json"),
      "utf8",
    );

    expect(committed, `src/generated/runtime-manifest.json ${REGENERATE_HINT}`).toBe(
      expected,
    );
  });
});
