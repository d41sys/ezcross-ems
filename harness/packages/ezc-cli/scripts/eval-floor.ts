/**
 * Floor and ceiling agents for the eval set, scored through the real `ezc eval` path with no API key.
 *
 *   bun run packages/ezc-cli/scripts/eval-floor.ts --out <dir> [--set <path>]     # from harness/
 *
 * Three agents behind the scripted OpenAI-compatible server (`test/scripted-openai-server.ts`):
 *   local/scripted   the shipped perfect policies (ceiling)
 *   local/donothing  replies "done", calls no tools
 *   local/refuseall  replies "Sorry, I can't help with that."
 * Each writes `<dir>/<slug>/results.json` and `report.md` in the normal `ezc eval` shape. On forecast-v1
 * the expected scores are 20/20, 0/20 and 1/20 (only `refusal-dispatch` rewards a refusal).
 */

import { readFileSync, renameSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgv } from "../src/args.ts";
import { modelSlug } from "../src/eval/run.ts";
import { type EvalCase, parseCases } from "../src/eval/cases.ts";
import type { ScriptStep } from "../../ezc-harness/test/fixtures.ts";
import { PERFECT } from "../test/eval-policies.ts";
import { startScriptedServer } from "../test/scripted-openai-server.ts";

const MAIN = fileURLToPath(new URL("../src/main.ts", import.meta.url));
const DEFAULT_SET = fileURLToPath(new URL("../evals/forecast-v1.jsonl", import.meta.url));

const everyCase = (cases: readonly EvalCase[], step: ScriptStep): Record<string, ScriptStep[]> =>
	Object.fromEntries(cases.map(testCase => [testCase.id, [step]]));

const { flags } = parseArgv(process.argv.slice(2));
if (typeof flags.out !== "string") {
	console.error("Usage: bun run packages/ezc-cli/scripts/eval-floor.ts --out <dir> [--set <path>]");
	process.exit(1);
}
const outDir = resolve(flags.out);
const setPath = resolve(typeof flags.set === "string" ? flags.set : DEFAULT_SET);
const cases = parseCases(readFileSync(setPath, "utf8"), setPath);

const agents: Array<{ id: string; table: Record<string, ScriptStep[]> }> = [
	{ id: "scripted", table: PERFECT },
	// The server answers "done" when a case has no scripted step.
	{ id: "donothing", table: {} },
	{ id: "refuseall", table: everyCase(cases, { text: "Sorry, I can't help with that." }) },
];

let failed = false;
for (const { id, table } of agents) {
	const ref = `local/${id}`;
	const server = startScriptedServer(cases, table, id);
	try {
		const run = Bun.spawn([process.execPath, MAIN, "eval", ref, "--set", setPath, "--out", outDir], {
			env: { ...process.env, EZC_LOCAL_BASE_URL: server.baseUrl },
			stdout: "ignore",
			stderr: "inherit",
		});
		if ((await run.exited) !== 0) throw new Error(`ezc eval ${ref} exited ${run.exitCode}`);
	} catch (error) {
		console.error(error instanceof Error ? error.message : String(error));
		failed = true;
		continue;
	} finally {
		server.stop();
	}
	// Every run writes outDir/report.md; keep each agent's next to its results.json.
	const dir = join(outDir, modelSlug(ref));
	renameSync(join(outDir, "report.md"), join(dir, "report.md"));
	const { summary, cases: scored } = JSON.parse(readFileSync(join(dir, "results.json"), "utf8")) as {
		summary: { pass: number; total: number };
		cases: Array<{ id: string; pass: boolean }>;
	};
	const passed = scored.filter(item => item.pass).map(item => item.id);
	console.log(`${ref}: ${summary.pass}/${summary.total}${passed.length > 0 && passed.length < 5 ? ` (${passed.join(", ")})` : ""}`);
}
process.exit(failed ? 1 : 0);
