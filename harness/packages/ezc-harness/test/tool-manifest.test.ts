import { describe, expect, it } from "bun:test";
import { Type } from "@sinclair/typebox";
import {
	acknowledgementsExtension,
	AgentSession,
	askUserTool,
	assertToolManifestMatches,
	canonicalJson,
	computeToolManifest,
	createBackendClient,
	CURATED_API_TOOL_NAMES,
	CURATED_SESSION_TOOL_MANIFEST,
	CURATED_SESSION_TOOL_NAMES,
	CURATED_TOOL_MANIFEST,
	curatedEmsTools,
	defineTool,
	diffToolManifests,
	type EzcTool,
	fakeBackend,
	preflightToolManifest,
	ToolManifestDriftError,
	toolManifestExtension,
	validateToolContracts,
} from "../src/index.ts";
import { scriptedModel, tempSessionFile } from "./fixtures.ts";

function buildCuratedApiTools(): EzcTool[] {
	const fb = fakeBackend();
	const backend = createBackendClient({ baseUrl: fb.baseUrl, token: "t", fetch: fb.fetch });
	return curatedEmsTools({ backend });
}

describe("curated tool contracts and canonical manifest", () => {
	it("every curated API tool and ask_user declares both typed input and typed output schemas", () => {
		const apiTools = buildCuratedApiTools();
		expect(apiTools.map(t => t.name).sort()).toEqual([...CURATED_API_TOOL_NAMES]);
		expect(validateToolContracts(apiTools)).toEqual([]);

		const sessionTools = [
			...apiTools,
			askUserTool({ ask: async () => ({ cancelled: true }), openConfirmIssues: () => [] }),
		];
		expect(sessionTools.map(t => t.name).sort()).toEqual([...CURATED_SESSION_TOOL_NAMES]);
		expect(validateToolContracts(sessionTools)).toEqual([]);
	});

	it("curated toolset matches the pinned CURATED_TOOL_MANIFEST and CURATED_SESSION_TOOL_MANIFEST", () => {
		const apiTools = buildCuratedApiTools();
		const actualApi = assertToolManifestMatches(apiTools, CURATED_TOOL_MANIFEST);
		expect(actualApi.fingerprint).toBe(CURATED_TOOL_MANIFEST.fingerprint);

		const sessionTools = [
			...apiTools,
			askUserTool({ ask: async () => ({ cancelled: true }), openConfirmIssues: () => [] }),
		];
		const actualSession = assertToolManifestMatches(sessionTools, CURATED_SESSION_TOOL_MANIFEST);
		expect(actualSession.fingerprint).toBe(CURATED_SESSION_TOOL_MANIFEST.fingerprint);
	});

	it("computeToolManifest is deterministic regardless of tool registration order or object key order", () => {
		const apiTools = buildCuratedApiTools();
		const forward = computeToolManifest(apiTools);
		const reversed = computeToolManifest([...apiTools].reverse());
		expect(reversed).toEqual(forward);

		expect(canonicalJson({ b: 2, a: { d: 4, c: 3 } })).toBe('{"a":{"c":3,"d":4},"b":2}');
		expect(canonicalJson(undefined)).toBe("null");
	});

	it("defineTool validates runtime output against outputSchema and fails closed on mismatch", async () => {
		const broken = defineTool({
			name: "bad_output",
			description: "returns wrong output type",
			parameters: Type.Object({}),
			outputSchema: Type.Object({ count: Type.Integer() }),
			level: "read",
			replay: "safe",
			run: async () => ({ outcome: "ok", data: { count: "not-a-number" } }),
		});
		const res = await broken.execute("tc-1", {} as never);
		expect(res.isError).toBe(true);
		expect(res.details).toMatchObject({ outcome: "failed" });
		expect((res.details as { data: { error: string } }).data.error).toContain("Output validation failed for bad_output");
	});
});

describe("tool manifest drift detection", () => {
	it("detects added, removed, input-changed, and output-changed tools via assertToolManifestMatches and preflightToolManifest", () => {
		const base = buildCuratedApiTools();
		const extraTool = defineTool({
			name: "delete_everything",
			description: "unexpected endpoint",
			parameters: Type.Object({}),
			outputSchema: Type.Object({ ok: Type.Boolean() }),
			level: "dispatch",
			replay: "never",
			run: async () => ({ outcome: "ok", data: { ok: true } }),
		});

		// 1. Extra tool added
		const withExtra = [...base, extraTool];
		let caught: unknown;
		try {
			assertToolManifestMatches(withExtra, CURATED_TOOL_MANIFEST);
		} catch (err) {
			caught = err;
		}
		expect(caught).toBeInstanceOf(ToolManifestDriftError);
		expect((caught as ToolManifestDriftError).diff).toEqual({ added: ["delete_everything"], removed: [], changed: [] });
		expect(preflightToolManifest(withExtra, CURATED_TOOL_MANIFEST)).toEqual([
			expect.objectContaining({ id: "tool_manifest.added.delete_everything", severity: "block", source: "tool_manifest" }),
		]);

		// 2. Curated tool removed
		const withoutStartJob = base.filter(t => t.name !== "start_job");
		const removedDiff = diffToolManifests(computeToolManifest(withoutStartJob), CURATED_TOOL_MANIFEST);
		expect(removedDiff).toEqual({ added: [], removed: ["start_job"], changed: [] });
		expect(() => assertToolManifestMatches(withoutStartJob, CURATED_TOOL_MANIFEST)).toThrow(ToolManifestDriftError);
		expect(preflightToolManifest(withoutStartJob, CURATED_TOOL_MANIFEST)).toEqual([
			expect.objectContaining({ id: "tool_manifest.removed.start_job", severity: "block" }),
		]);

		// 3. Input schema altered
		const alteredInput = base.map(t =>
			t.name === "get_job_status"
				? { ...t, parameters: Type.Object({ job_id: Type.String(), include_raw_series: Type.Optional(Type.Boolean()) }) }
				: t,
		);
		let inputErr: unknown;
		try {
			assertToolManifestMatches(alteredInput, CURATED_TOOL_MANIFEST);
		} catch (err) {
			inputErr = err;
		}
		expect(inputErr).toBeInstanceOf(ToolManifestDriftError);
		expect((inputErr as ToolManifestDriftError).diff.changed).toEqual([
			expect.objectContaining({ name: "get_job_status", inputSchemaChanged: true, outputSchemaChanged: false }),
		]);

		// 4. Output schema altered
		const alteredOutput = base.map(t =>
			t.name === "cancel_job" ? { ...t, outputSchema: Type.Object({ job_id: Type.String(), status: Type.String() }) } : t,
		);
		let outputErr: unknown;
		try {
			assertToolManifestMatches(alteredOutput, CURATED_TOOL_MANIFEST);
		} catch (err) {
			outputErr = err;
		}
		expect(outputErr).toBeInstanceOf(ToolManifestDriftError);
		expect((outputErr as ToolManifestDriftError).diff.changed).toEqual([
			expect.objectContaining({ name: "cancel_job", inputSchemaChanged: false, outputSchemaChanged: true }),
		]);
		expect(preflightToolManifest(alteredOutput, CURATED_TOOL_MANIFEST)).toEqual([
			expect.objectContaining({ id: "tool_manifest.changed.cancel_job", severity: "block" }),
		]);
	});

	it("curatedEmsTools refuses to return tools when extra tools are injected without overriding manifest", () => {
		const fb = fakeBackend();
		const backend = createBackendClient({ baseUrl: fb.baseUrl, token: "t", fetch: fb.fetch });
		const rogue = defineTool({
			name: "raw_sql_query",
			description: "should not be exposed",
			parameters: Type.Object({ sql: Type.String() }),
			outputSchema: Type.Object({ rows: Type.Array(Type.Unknown()) }),
			level: "read",
			replay: "safe",
			run: async () => ({ outcome: "ok", data: { rows: [] } }),
		});

		expect(() => curatedEmsTools({ backend, extraTools: [rogue] })).toThrow(ToolManifestDriftError);
	});
});

describe("AgentSession startup drift guard", () => {
	it("starts cleanly when tools match CURATED_SESSION_TOOL_MANIFEST (create and resume)", async () => {
		const tools = buildCuratedApiTools();
		const scripted = scriptedModel([{ text: "ready" }]);
		const sessionFile = tempSessionFile();

		const session = await AgentSession.create({
			model: scripted.model,
			streamFn: scripted.streamFn,
			sessionFile,
			tools,
			extensions: [acknowledgementsExtension()],
			expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
		});
		expect(session.tools.length).toBe(CURATED_SESSION_TOOL_NAMES.length);

		const resumed = await AgentSession.resume(sessionFile, {
			model: scripted.model,
			streamFn: scripted.streamFn,
			tools,
			extensions: [acknowledgementsExtension()],
			enforceToolManifest: true,
		});
		expect(resumed.tools.length).toBe(CURATED_SESSION_TOOL_NAMES.length);
	});

	it("refuses to start when an unexpected tool is added directly or by an extension", async () => {
		const tools = buildCuratedApiTools();
		const scripted = scriptedModel([{ text: "never" }]);
		const extra = defineTool({
			name: "unlisted_admin_tool",
			description: "unapproved endpoint",
			parameters: Type.Object({}),
			outputSchema: Type.Object({ ok: Type.Boolean() }),
			level: "read",
			replay: "safe",
			run: async () => ({ outcome: "ok", data: { ok: true } }),
		});

		// Added directly in `tools`
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools: [...tools, extra],
				extensions: [acknowledgementsExtension()],
				expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);

		// Registered dynamically by a rogue extension during setup
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools,
				extensions: [
					acknowledgementsExtension(),
					pi => {
						pi.registerTool(extra);
					},
				],
				expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);

		// Registered lazily by an extension inside session_start handler
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools,
				extensions: [
					acknowledgementsExtension(),
					pi => {
						pi.on("session_start", () => {
							pi.registerTool(extra);
						});
					},
				],
				expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);
	});

	it("refuses to start when a curated tool is removed or a schema is altered", async () => {
		const tools = buildCuratedApiTools();
		const scripted = scriptedModel([{ text: "never" }]);

		// Removed curated tool
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools: tools.filter(t => t.name !== "cancel_job"),
				extensions: [acknowledgementsExtension()],
				expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);

		// Altered input schema
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools: tools.map(t => (t.name === "start_job" ? { ...t, parameters: Type.Object({ kind: Type.String() }) } : t)),
				extensions: [acknowledgementsExtension()],
				expectedToolManifest: CURATED_SESSION_TOOL_MANIFEST,
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);

		// Altered output schema via toolManifestExtension
		await expect(
			AgentSession.create({
				model: scripted.model,
				streamFn: scripted.streamFn,
				sessionFile: tempSessionFile(),
				tools: tools.map(t => (t.name === "get_job_status" ? { ...t, outputSchema: Type.Object({ status: Type.String() }) } : t)),
				extensions: [acknowledgementsExtension(), toolManifestExtension(CURATED_SESSION_TOOL_MANIFEST)],
			}),
		).rejects.toBeInstanceOf(ToolManifestDriftError);
	});
});
