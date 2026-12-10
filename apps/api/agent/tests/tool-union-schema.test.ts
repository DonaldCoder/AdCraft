import { describe, expect, it } from "vitest";

import {
  needsToolResultEnvelope,
  toolParametersSchema,
  toolResultValue,
} from "../src/pi-structured-transport.js";

describe("tool union schema envelope", () => {
  const unionSchema = {
    $defs: {
      BriefA: { type: "object", properties: { kind: { const: "a" } }, required: ["kind"] },
      BriefB: { type: "object", properties: { kind: { const: "b" } }, required: ["kind"] },
    },
    oneOf: [{ $ref: "#/$defs/BriefA" }, { $ref: "#/$defs/BriefB" }],
  };

  it("wraps root discriminated unions under properties.result and hoists $defs", () => {
    expect(needsToolResultEnvelope(unionSchema)).toBe(true);
    const wrapped = toolParametersSchema(unionSchema);
    expect(wrapped.type).toBe("object");
    expect(wrapped.required).toEqual(["result"]);
    expect(wrapped.additionalProperties).toBe(false);
    expect(wrapped.$defs).toEqual(unionSchema.$defs);
    expect((wrapped.properties as Record<string, unknown>).result).toEqual({
      oneOf: unionSchema.oneOf,
    });
  });

  it("leaves plain object schemas untouched", () => {
    const plain = { type: "object", properties: { title: { type: "string" } } };
    expect(needsToolResultEnvelope(plain)).toBe(false);
    expect(toolParametersSchema(plain)).toBe(plain);
  });

  it("unwraps object and JSON-stringified result envelopes", () => {
    expect(toolResultValue(unionSchema, { result: { kind: "a" } })).toEqual({ kind: "a" });
    expect(toolResultValue(unionSchema, { result: '{"kind":"b"}' })).toEqual({ kind: "b" });
  });
});
