/**
 * Curated EMS tool manifest and startup drift guard (Issue #26, rust-agent-core.md §3.1).
 *
 * The agent exposes a hand-picked set of tools rather than every backend REST endpoint.
 * Every curated tool declares typed input (`parameters`) and output (`outputSchema`)
 * schemas. At startup, the agent computes a deterministic canonical SHA-256 manifest
 * over `{ name, inputSchema, outputSchema }` and refuses to start (`ToolManifestDriftError`)
 * if any tool was added, removed, or had its input/output schema altered unexpectedly.
 *
 * Core-owned authority levels (`CURATED_API_TOOL_LEVELS`, `CURATED_SESSION_TOOL_LEVELS`)
 * keep approval decisions authoritative in the agent core regardless of any tool-declared
 * read-only flags.
 */

import { createHash } from "node:crypto";
import type { ExtensionFactory } from "../extensions/types.ts";
import type { EzcTool, ToolLevel } from "../tool.ts";
import { experimentTools } from "./experiment-tools.ts";
import { forecastTools, type ForecastToolDeps } from "./forecast-tools.ts";
import { jobTools } from "./job-tools.ts";
import { paperTools } from "./paper-tools.ts";
import { regulationTools } from "./regulation-tools.ts";

export interface ToolManifestEntry {
	readonly name: string;
	readonly inputSchemaHash: string;
	readonly outputSchemaHash: string;
	/** SHA-256 over canonical `{ name, inputSchema, outputSchema }`. */
	readonly hash: string;
}

export interface ToolManifest {
	readonly version: 1;
	/** Deterministically sorted by tool `name` (code-unit order). */
	readonly tools: readonly ToolManifestEntry[];
	/** SHA-256 over canonical `tools`. */
	readonly fingerprint: string;
}

export interface ToolManifestSchemaChange {
	readonly name: string;
	readonly inputSchemaChanged: boolean;
	readonly outputSchemaChanged: boolean;
	readonly expectedHash: string;
	readonly actualHash: string;
}

export interface ToolManifestDiff {
	readonly added: readonly string[];
	readonly removed: readonly string[];
	readonly changed: readonly ToolManifestSchemaChange[];
}

export class ToolManifestDriftError extends Error {
	readonly diff: ToolManifestDiff;
	readonly expectedFingerprint: string;
	readonly actualFingerprint: string;

	constructor(diff: ToolManifestDiff, expectedFingerprint: string, actualFingerprint: string) {
		const parts: string[] = [];
		if (diff.added.length > 0) parts.push(`added: ${diff.added.join(", ")}`);
		if (diff.removed.length > 0) parts.push(`removed: ${diff.removed.join(", ")}`);
		if (diff.changed.length > 0) {
			parts.push(
				`changed: ${diff.changed
					.map(item => {
						const sides = [item.inputSchemaChanged ? "input" : "", item.outputSchemaChanged ? "output" : ""].filter(Boolean);
						return `${item.name} (${sides.length > 0 ? sides.join("+") : "schema"})`;
					})
					.join(", ")}`,
			);
		}
		const summary = parts.length > 0 ? parts.join("; ") : `fingerprint mismatch (${actualFingerprint} !== ${expectedFingerprint})`;
		super(`Tool manifest drift detected: ${summary}`);
		this.name = "ToolManifestDriftError";
		this.diff = diff;
		this.expectedFingerprint = expectedFingerprint;
		this.actualFingerprint = actualFingerprint;
	}
}

/** Deterministic canonical JSON serialization with sorted object keys and stripped `undefined` entries. */
export function canonicalJson(value: unknown): string {
	if (value === undefined) return "null";
	if (value === null || typeof value !== "object") return JSON.stringify(value) ?? "null";
	if (Array.isArray(value)) {
		return `[${value.map(item => (item === undefined ? "null" : canonicalJson(item))).join(",")}]`;
	}
	const record = value as Record<string, unknown>;
	const keys = Object.keys(record).sort();
	const pairs: string[] = [];
	for (const key of keys) {
		const entry = record[key];
		if (entry === undefined) continue;
		pairs.push(`${JSON.stringify(key)}:${canonicalJson(entry)}`);
	}
	return `{${pairs.join(",")}}`;
}

function sha256Hex(value: string): string {
	return createHash("sha256").update(value).digest("hex");
}

function compareNames(a: string, b: string): number {
	return a < b ? -1 : a > b ? 1 : 0;
}

/** Verify that every tool exposes both a typed input `parameters` schema and a typed `outputSchema`. */
export function validateToolContracts(tools: readonly EzcTool[]): string[] {
	const violations: string[] = [];
	for (const tool of tools) {
		if (!tool.parameters || typeof tool.parameters !== "object") {
			violations.push(`${tool.name}: missing typed input parameters schema`);
		}
		if (!tool.outputSchema || typeof tool.outputSchema !== "object") {
			violations.push(`${tool.name}: missing typed outputSchema`);
		}
	}
	return violations;
}

/** Compute a deterministic canonical SHA-256 manifest over `{ name, inputSchema, outputSchema }`. */
export function computeToolManifest(tools: readonly EzcTool[]): ToolManifest {
	const seen = new Set<string>();
	for (const tool of tools) {
		if (seen.has(tool.name)) throw new Error(`Duplicate tool name in manifest: ${tool.name}`);
		seen.add(tool.name);
	}
	const sorted = [...tools].sort((a, b) => compareNames(a.name, b.name));
	const entries: ToolManifestEntry[] = sorted.map(tool => {
		const inputSchema = tool.parameters;
		const outputSchema = tool.outputSchema ?? null;
		const inputSchemaHash = sha256Hex(canonicalJson(inputSchema));
		const outputSchemaHash = sha256Hex(canonicalJson(outputSchema));
		const hash = sha256Hex(canonicalJson({ name: tool.name, inputSchema, outputSchema }));
		return { name: tool.name, inputSchemaHash, outputSchemaHash, hash };
	});
	const fingerprint = sha256Hex(canonicalJson(entries));
	return { version: 1, tools: entries, fingerprint };
}

/** Compute added, removed, and schema-changed tools between an actual manifest and an expected manifest. */
export function diffToolManifests(actual: ToolManifest, expected: ToolManifest): ToolManifestDiff {
	const actualByName = new Map(actual.tools.map(entry => [entry.name, entry]));
	const expectedByName = new Map(expected.tools.map(entry => [entry.name, entry]));

	const added: string[] = [];
	const removed: string[] = [];
	const changed: ToolManifestSchemaChange[] = [];

	for (const entry of actual.tools) {
		const pinned = expectedByName.get(entry.name);
		if (!pinned) {
			added.push(entry.name);
			continue;
		}
		if (entry.hash !== pinned.hash || entry.inputSchemaHash !== pinned.inputSchemaHash || entry.outputSchemaHash !== pinned.outputSchemaHash) {
			changed.push({
				name: entry.name,
				inputSchemaChanged: entry.inputSchemaHash !== pinned.inputSchemaHash,
				outputSchemaChanged: entry.outputSchemaHash !== pinned.outputSchemaHash,
				expectedHash: pinned.hash,
				actualHash: entry.hash,
			});
		}
	}

	for (const pinned of expected.tools) {
		if (!actualByName.has(pinned.name)) {
			removed.push(pinned.name);
		}
	}

	return { added, removed, changed };
}

/** Assert that `tools` matches `expected` exactly; throws `ToolManifestDriftError` on any drift. */
export function assertToolManifestMatches(tools: readonly EzcTool[], expected: ToolManifest): ToolManifest {
	const actual = computeToolManifest(tools);
	const diff = diffToolManifests(actual, expected);
	if (diff.added.length > 0 || diff.removed.length > 0 || diff.changed.length > 0 || actual.fingerprint !== expected.fingerprint) {
		throw new ToolManifestDriftError(diff, expected.fingerprint, actual.fingerprint);
	}
	return actual;
}

/** Authoritative core-owned authority levels for the curated EMS API tools. */
export const CURATED_API_TOOL_LEVELS: Readonly<Record<string, ToolLevel>> = {
	cancel_job: "write_task",
	create_forecast_task: "write_task",
	forecast_pipeline: "simulate",
	get_experiment: "read",
	get_job_status: "read",
	get_runs: "read",
	list_datasets: "read",
	list_experiments: "read",
	list_forecast_tasks: "read",
	model_catalog: "read",
	run_forecast: "simulate",
	search_eu_law: "read",
	search_papers: "read",
	start_job: "simulate",
	update_forecast_task: "write_task",
};

/** Authoritative core-owned authority levels for the full curated session toolset (API tools + `ask_user`). */
export const CURATED_SESSION_TOOL_LEVELS: Readonly<Record<string, ToolLevel>> = {
	ask_user: "read",
	...CURATED_API_TOOL_LEVELS,
};

/** Sorted allowlist of the hand-picked EMS API tools. */
export const CURATED_API_TOOL_NAMES: readonly string[] = Object.keys(CURATED_API_TOOL_LEVELS).sort(compareNames);

/** Sorted allowlist of the curated session tools (API tools + `ask_user`). */
export const CURATED_SESSION_TOOL_NAMES: readonly string[] = Object.keys(CURATED_SESSION_TOOL_LEVELS).sort(compareNames);

/** Pinned manifest for the curated EMS API tools returned by `curatedEmsTools()`. */
export const CURATED_TOOL_MANIFEST: ToolManifest = {
	version: 1,
	tools: [
		{
			name: "cancel_job",
			inputSchemaHash: "ca8b87fb72c489ea9903f3743778eff0759f356f766ee7d8446b55b95f9b01e5",
			outputSchemaHash: "5c268d8824c95f5b7ce988ee5a9ad15cc2d6bc7d56975304dfec76cddeebd9aa",
			hash: "8fc6e7d8ba7d262c6fd5bb96162a695f2a87bc5e3ce38e1d46a06715f3a7f279",
		},
		{
			name: "create_forecast_task",
			inputSchemaHash: "67d7b139a1be3f016df26731c1f22c7489b6416c1c3e7f9f70922173dc1bda42",
			outputSchemaHash: "420352c3509d2eed14a367a2016bfa228329432a2c5b6cb85f5aff369e9195ca",
			hash: "cfed21683c61925bbd55e943a327bbe57f747390b717ca5764e5a47b8e621d9a",
		},
		{
			name: "forecast_pipeline",
			inputSchemaHash: "76dc0c314dc79639e91edb73fcc777cef0b617b508a7bce95bd9868227e0639c",
			outputSchemaHash: "c571eadfdc914d1ce231e226d3fc481088a4a31eefbc6002ceb1b3c42bfd1ceb",
			hash: "f73c2c3876f7d431b39c8c39b7723e15dd9990bd18e093a07e09bfd9d3e04f77",
		},
		{
			name: "get_experiment",
			inputSchemaHash: "c1bd5784801978f676e7005702e3d8abfb32c50568037e9dc3e1d83b315e3e8a",
			outputSchemaHash: "54d2e2445aa66b6b317326300b4f598a69fd40f9cb97c1978c17bd1c62480021",
			hash: "1adb4ec6c8551c58f925cbe980a70779199ecbbc1959a5d1a80f7cc3caf6c1c7",
		},
		{
			name: "get_job_status",
			inputSchemaHash: "6ee7090bee9944cdd968ef1958c41db3ba1e05c881a82856638e277b4441b963",
			outputSchemaHash: "537b314655146b12f71e04f85f335894dc411d75e0dfa3275a632103de02e2df",
			hash: "d123681e7f0f76a69a5a7609cbbb1889fa7ac9f774d15ddbeb98c5375235b0a4",
		},
		{
			name: "get_runs",
			inputSchemaHash: "a3631e35815b6817805fa7659cc886208b828c49e9781243802bf6bb712a6c1e",
			outputSchemaHash: "f66fcc196e38d78602494c9ff6005ec77eb8ce7b01667c3ab430cfce42288d06",
			hash: "f68e077a665f3b10cad9f749873c11f60109ebdb7a4d76c0df7336729fe5f5a6",
		},
		{
			name: "list_datasets",
			inputSchemaHash: "efddc7bd8bbcef73a14eb1ace1ffdaec81e518ef1e13c1e9271d0b8acb694a49",
			outputSchemaHash: "de087ba4f2873cbf8b429cf1b9b1444f391a8f917c275fee4f6cffdcfaf5980f",
			hash: "68903cf3180883f558d9a8d7deda8926acd7a235e78f818e44d5bce5450bd868",
		},
		{
			name: "list_experiments",
			inputSchemaHash: "b567f5e3be1bc6390bffded8ab8f2e35afc93d43b8bcac81b2acf192b2d4688f",
			outputSchemaHash: "e4f96ff19081b43b71fd47a015833cb8a0854dfd686063af860af6342cca1095",
			hash: "526c0b27229ba4a51275d20e227d1233550856c2624b9495ff8f1e71515b1063",
		},
		{
			name: "list_forecast_tasks",
			inputSchemaHash: "efddc7bd8bbcef73a14eb1ace1ffdaec81e518ef1e13c1e9271d0b8acb694a49",
			outputSchemaHash: "4b724183c4b822b6ae93233e2e5226e937eec116549f02d244bc5a37937d7cbd",
			hash: "91c4629deddf45a357bfef4c4e6145b64bedfe507d91513770c89a0b49c430bf",
		},
		{
			name: "model_catalog",
			inputSchemaHash: "4fc864e51ef1af8f4741c37f1d49aac422a83a05e97dc8116fa79b0aa2426cdf",
			outputSchemaHash: "b84b3ac41c421a1d0decfe5f8a0393f03efac2d598111915931975fa018642c2",
			hash: "15885c03d31767cdccb509494f56b85a4ccf535c2dece0b3d74c311c1e52de57",
		},
		{
			name: "run_forecast",
			inputSchemaHash: "b96ea9f2832a752273ccf3022a3d3aa6151ba2f935a81b65db3ac67a7a908ed5",
			outputSchemaHash: "2db60744a6217de8f041af86ab32b9994b4d2e79dbdf1bc21f4f8ab1613e20e6",
			hash: "2d452bab14ca618f993679b86b36140e3abbef2598098b59cabd79624b921003",
		},
		{
			name: "search_eu_law",
			inputSchemaHash: "bf88d0fba81b93f54d42cc5a49a958f7b79f4851eb739dcec94ea1c69dbff270",
			outputSchemaHash: "7d2e15b7c58a2b4b49256f0dd8aad10cbcacf6ee5aed165f3a3f447c3ee79a0c",
			hash: "63b2a91628ffd7c7879e37887f6b0f5b0c1cdeac122414698c254607983327c5",
		},
		{
			name: "search_papers",
			inputSchemaHash: "af0672ffa53ff3a91221526076c3ff5bc9335ef83cc9230ea47e0410bc3ecab2",
			outputSchemaHash: "e56b7d1bf61692401770ca6f4c933d4607220ae4b7ca896ab023b392326e3fe0",
			hash: "7c42b9ca4ec0f6e4f33026b55ae91976600664429632e31763f449382a1319c1",
		},
		{
			name: "start_job",
			inputSchemaHash: "49beda7645e198e7d533903f1b8fdaa6a089e9d9203bd20c3ce1ac09abdcab70",
			outputSchemaHash: "537b314655146b12f71e04f85f335894dc411d75e0dfa3275a632103de02e2df",
			hash: "4c4151376658143e5263e61bf37518c840cb1e91b564551d9f79312d2549df3d",
		},
		{
			name: "update_forecast_task",
			inputSchemaHash: "ca2c2aa21e85cb69a1543f86dbb2fa307ba3340d5ef6d47fb84266226198a1c1",
			outputSchemaHash: "e3efb18abde40054979ba0b24a7ddf50ad9e74321a016d34fd8f61da7bcc1d21",
			hash: "2cf7edd086aa709a7f109ee12da24039008d17bc4c9c511a53f6712db2dae293",
		},
	],
	fingerprint: "5fb82faaa8b4f82be4e758319a896295860db2f122eac72c0758396b11d21716",
};

/** Pinned manifest for the curated session tools (API tools + `ask_user`). */
export const CURATED_SESSION_TOOL_MANIFEST: ToolManifest = {
	version: 1,
	tools: [
		{
			name: "ask_user",
			inputSchemaHash: "8ce49de16bc7bf335368184286ba40d44ced4ab20fd68cc07f8d5ca1b6ed2bc4",
			outputSchemaHash: "88288db22bcb038d428a56e07304ff0ebf53a5d37558bd51985b84438b3849bd",
			hash: "6807c20e54c7236c298013dc1642cdecff975fc51fb39de6723f3f4babb732b7",
		},
		...CURATED_TOOL_MANIFEST.tools,
	],
	fingerprint: "b1bdab92e2374d716407432a2b2ba50a9b88d4677c730e132c4536267baa3e06",
};

/** Extension that fails session startup if the registered tools drift from `expected`. */
export function toolManifestExtension(expected: ToolManifest = CURATED_SESSION_TOOL_MANIFEST): ExtensionFactory {
	return pi => {
		pi.on("session_start", () => {
			assertToolManifestMatches(pi.getAllTools(), expected);
		});
	};
}

export interface CuratedEmsToolDeps extends ForecastToolDeps {
	/** Optional extra tools appended to the curated set (will trip drift check unless `expectedManifest` is overridden). */
	extraTools?: readonly EzcTool[];
	/** Manifest to enforce before returning tools (defaults to `CURATED_TOOL_MANIFEST`). */
	expectedManifest?: ToolManifest;
	/** Enforce manifest verification before returning tools (default: true). */
	enforceManifest?: boolean;
}

/**
 * Assemble the curated, hand-picked EMS API toolset (forecast, experiment, regulation, paper, and job tools).
 * Enforces `CURATED_TOOL_MANIFEST` by default so unexpected tool additions, removals, or schema changes fail fast.
 */
export function curatedEmsTools(deps: CuratedEmsToolDeps): EzcTool[] {
	const tools: EzcTool[] = [
		...forecastTools(deps),
		...experimentTools({ backend: deps.backend }),
		...regulationTools({ backend: deps.backend }),
		...paperTools({ backend: deps.backend }),
		...jobTools({ backend: deps.backend }),
		...(deps.extraTools ?? []),
	];
	if (deps.enforceManifest !== false) {
		assertToolManifestMatches(tools, deps.expectedManifest ?? CURATED_TOOL_MANIFEST);
	}
	return tools;
}
