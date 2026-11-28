import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import { validateToolArguments } from "@ezcross/ezc-ai";

describe("validateToolArguments", () => {
	it("coerces string numbers to numbers", () => {
		const tool = {
			name: "n",
			description: "",
			parameters: Type.Object({ count: Type.Number() }),
		};
		const args = validateToolArguments(tool, {
			type: "toolCall",
			id: "1",
			name: "n",
			arguments: { count: "24" },
		});
		expect(args).toEqual({ count: 24 });
	});

	it("omits null on optional fields", () => {
		const tool = {
			name: "n",
			description: "",
			parameters: Type.Object({
				name: Type.String(),
				note: Type.Optional(Type.String()),
			}),
		};
		const args = validateToolArguments(tool, {
			type: "toolCall",
			id: "1",
			name: "n",
			arguments: { name: "a", note: null },
		});
		expect(args).toEqual({ name: "a" });
		expect("note" in args).toBe(false);
	});

	it("throws on parse-error sentinels", () => {
		const tool = {
			name: "n",
			description: "",
			parameters: Type.Object({ value: Type.String() }),
		};
		expect(() =>
			validateToolArguments(tool, {
				type: "toolCall",
				id: "1",
				name: "n",
				arguments: { __parseError: "bad", __rawJson: "{" },
			}),
		).toThrow(/not valid JSON/);
	});
});
