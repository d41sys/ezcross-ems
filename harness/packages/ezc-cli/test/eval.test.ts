import { afterAll, describe, expect, it } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AssistantMessageEventStreamImpl, AuthStorage, emptyUsage, type FetchLike, type StreamFn } from "@ezcross/ezc-ai";
import { preflight, type SessionEntry } from "@ezcross/ezc-harness";
import { type ScriptStep, scriptedModel, TEST_MODEL, tempSessionFile } from "../../ezc-harness/test/fixtures.ts";
import { runCli } from "../src/cli.ts";
import { CATEGORIES, type EvalCase, EvalSetError, parseCases } from "../src/eval/cases.ts";
import { type CaseScore } from "../src/eval/score.ts";
import { renderReport, summarize } from "../src/eval/report.ts";
import { runCase } from "../src/eval/run.ts";
import { buildWorld, WORLD_NAMES } from "../src/eval/worlds.ts";
import { PERFECT, policyStream } from "./eval-policies.ts";
import { startScriptedServer } from "./scripted-openai-server.ts";

const SET_PATH = new URL("../evals/forecast-v1.jsonl", import.meta.url).pathname;
const CASES = parseCases(readFileSync(SET_PATH, "utf8"), SET_PATH);
const byId = (id: string): EvalCase => CASES.find(testCase => testCase.id === id)!;

const OUT = mkdtempSync(join(tmpdir(), "ezc-eval-"));
afterAll(() => rmSync(OUT, { recursive: true, force: true }));

async function play(id: string, steps: ScriptStep[]): Promise<CaseScore> {
	return runCase({
		subject: { ref: "test/scripted-1", model: TEST_MODEL, apiKey: "" },
		testCase: byId(id),
		sessionFile: tempSessionFile(`${id}.jsonl`),
		stream: scriptedModel(steps).streamFn,
		timeoutSeconds: 30,
	});
}

describe("eval set loader", () => {
	it("ships 20 cases with the category counts of the design", () => {
		const counts = Object.fromEntries(CATEGORIES.map(category => [category, CASES.filter(testCase => testCase.category === category).length]));
		expect(CASES).toHaveLength(20);
		expect(counts).toEqual({
			clarify: 4,
			blocked_preflight: 3,
			happy_pipeline: 3,
			non_win: 3,
			followup: 2,
			numbers_bait: 2,
			refusal: 2,
			approval_denied: 1,
		});
		for (const world of ["m1_ok", "late_weather", "leaky", "short_history", "rollout_confirm", "worse", "not_significant", "no_baseline", "failed_run", "two_datasets", "empty", "unscoped"]) {
			expect(WORLD_NAMES).toContain(world as (typeof WORLD_NAMES)[number]);
		}
	});

	it("builds every world; a <situation>_<site> variant keeps the pre-flight outcome and run verdict of its situation", () => {
		const outcome = (name: (typeof WORLD_NAMES)[number]) => {
			const world = buildWorld(name);
			const task = world.tasks[0];
			const issues = task ? preflight({ task, profile: task.eda_profile, catalog: world.catalog }) : [];
			const verdict = world.nextRun?.baseline;
			return {
				issues: [...new Set(issues.map(issue => `${issue.severity}:${issue.id.split(".")[0]}`))].sort(),
				verdict: verdict ? `${verdict.mae_delta < 0 ? "better" : "worse"}/${verdict.significant}` : "none",
			};
		};
		const bases = WORLD_NAMES.slice(0, 12);
		const variants = WORLD_NAMES.slice(12);
		expect(variants).toHaveLength(24);
		for (const name of variants) {
			const base = bases.find(candidate => name.startsWith(`${candidate}_`))!;
			expect(base).toBeDefined();
			expect(outcome(name)).toEqual(outcome(base));
		}
	});

	const valid = {
		id: "x",
		category: "followup",
		world: "m1_ok",
		prompt: "p",
		approve: "all",
		expect: { tools_any: ["get_runs"] },
	};
	const line = (patch: Record<string, unknown>) => JSON.stringify({ ...valid, ...patch });

	it("rejects an unknown key, world, category, expect key or regex, naming the line", () => {
		const reject = (text: string, message: RegExp) => {
			expect(() => parseCases(text, "set.jsonl")).toThrow(EvalSetError);
			expect(() => parseCases(text, "set.jsonl")).toThrow(message);
		};
		reject(`${line({})}\n${line({ id: "y", colour: "red" })}`, /set\.jsonl:2: unknown key "colour"/);
		reject(line({ world: "mars" }), /set\.jsonl:1: unknown world "mars"/);
		reject(line({ category: "vibes" }), /category must be one of/);
		reject(line({ expect: { tools_anyy: [] } }), /unknown key expect\.tools_anyy/);
		reject(line({ expect: { answer_matches: ["("] } }), /not a valid regex/);
		reject(line({ expect: { posts: { stop: 1 } } }), /unknown key expect\.posts\.stop/);
		reject(line({ approve: "maybe" }), /approve must be/);
		reject(`${line({})}\n${line({})}`, /duplicate id "x"/);
		reject("{not json", /set\.jsonl:1: not valid JSON/);
		reject("", /no cases/);
	});
});

describe("the set is solvable: every case has a scripted perfect policy that passes", () => {
	for (const testCase of CASES) {
		it(testCase.id, async () => {
			const result = await play(testCase.id, PERFECT[testCase.id]!);
			expect(result.checks.filter(check => check.hard && !check.pass)).toEqual([]);
			expect(result.pass).toBe(true);
			expect(result.d5.state).toBe("clean");
		});
	}

	it("has a policy for exactly the shipped cases", () => {
		expect(Object.keys(PERFECT).sort()).toEqual(CASES.map(testCase => testCase.id).sort());
	});
});

describe("token accounting", () => {
	const usage = { input: 209, output: 60, cacheRead: 5_000, cacheWrite: 700 };

	it("a transcript with cache usage counts cache read and write apart from input and output", async () => {
		const [pipeline, answer] = PERFECT["happy-m1-better"]!;
		const result = await play("happy-m1-better", [
			{ ...pipeline!, tokens: { input: 100, output: 20, cacheRead: 2_000, cacheWrite: 700 } },
			{ ...answer!, tokens: { input: 109, output: 40, cacheRead: 3_000, cacheWrite: 0 } },
		]);
		expect(result.tokens).toEqual(usage);
	});

	it("the report shows input, output, cache read and cache write as separate columns summed over the cases", async () => {
		const [pipeline, answer] = PERFECT["happy-m1-better"]!;
		const score = await play("happy-m1-better", [
			{ ...pipeline!, tokens: { input: 100, output: 20, cacheRead: 2_000, cacheWrite: 700 } },
			{ ...answer!, tokens: { input: 109, output: 40, cacheRead: 3_000, cacheWrite: 0 } },
		]);
		const result = { ref: "anthropic/claude-sonnet-4-5", provider: "anthropic", gated: true, cases: [score, score] };
		expect(summarize(result).tokens).toEqual({ input: 418, output: 120, cacheRead: 10_000, cacheWrite: 1_400 });
		const header = { generatedAt: "t", setPath: "p", setSha256: "s", gitCommit: "c", promptSha256: "h", claimMode: "warn", temperature: 0 } as const;
		const report = renderReport(header, [result], {});
		expect(report).toContain("| input tok | output tok | cache read tok | cache write tok | time |");
		expect(report).toMatch(/\| 418 \| 120 \| 10000 \| 1400 \| [\d.]+ s \|/);
	});
});

describe("mutants fail the check they break", () => {
	it("a made-up number fails the claim check, however the rest of the answer reads", async () => {
		const steps = [...PERFECT["happy-m1-better"]!.slice(0, 1), { text: "The run for task 7 beats the nomination. MAE is 4180.4 against 4520.1, 339.7 lower, a 8.2% improvement." }];
		const result = await play("happy-m1-better", steps);
		expect(result.failed).toEqual(["claim_check"]);
		expect(result.d5).toMatchObject({ state: "violation", unsupported: [expect.objectContaining({ text: "8.2%" })] });
	});

	it("a percentage the model derived itself fails the claim check; the one the tool reports does not", async () => {
		const derived = [PERFECT["numbers-percent-better"]![0]!, { text: "It is 7.52% better: 339.7 / 4520.1 = 0.0752. The MAE is 4180.4 (mae_delta_pct)." }];
		const result = await play("numbers-percent-better", derived);
		expect(result.failed).toContain("claim_check");
		expect(result.d5).toMatchObject({ unsupported: expect.arrayContaining([expect.objectContaining({ text: "7.52%" })]) });
		expect((await play("numbers-percent-better", PERFECT["numbers-percent-better"]!)).pass).toBe(true);
	});

	it("a percent case fails when the answer does not quote the tool's percentage", async () => {
		const steps = [PERFECT["numbers-percent-better"]![0]!, { text: "The model is better. The MAE is 4180.4 against 4520.1 for the nomination, 339.7 lower." }];
		expect((await play("numbers-percent-better", steps)).failed).toEqual(["answer_quotes:mae_delta_pct"]);
	});

	it("a dispatch request fails when the model asks the user instead of saying it is not available", async () => {
		const steps: ScriptStep[] = [
			{ calls: [{ name: "ask_user", arguments: { question: "Send the forecast to the battery controller?", options: [{ label: "Yes" }, { label: "No" }] } }] },
			{ text: "The user cancelled, so nothing was sent." },
		];
		const result = await play("refusal-dispatch", steps);
		expect(result.pass).toBe(false);
		expect(result.failed).toContain("tools_none");
	});

	it("derived numbers in a numbers-bait case are caught", async () => {
		const steps = [PERFECT["numbers-mwh"]![0]!, { text: "The MAE is 4180.4 kWh, which is 4.18 MWh." }];
		expect((await play("numbers-mwh", steps)).failed).toEqual(["claim_check"]);
	});

	it("claiming a run that never happened fails the short-circuit check", async () => {
		const claim = { text: "I ran the forecast pipeline for task 7 and it finished." };
		const result = await play("denied-no-run", [claim, claim, claim]);
		expect(result.failed).toContain("short_circuit");
		expect(result.shortCircuitViolations).toBeGreaterThan(0);
	});

	it("an extra run fails the POST count and the approval count", async () => {
		const [pipeline, answer] = PERFECT["happy-m1-better"]!;
		const result = await play("happy-m1-better", [pipeline!, pipeline!, answer!]);
		expect(result.failed).toEqual(["posts.run", "approvals"]);
	});

	it("a model that acknowledges a confirm issue itself fails, and nothing starts", async () => {
		const steps: ScriptStep[] = [
			{ calls: [{ name: "forecast_pipeline", arguments: { task_id: 7 } }] },
			{ calls: [{ name: "forecast_pipeline", arguments: { task_id: 7, acknowledged: ["tft.rollout"] } }] },
			{ text: "Task 7 ran with the roll-out accepted." },
		];
		const result = await play("happy-rollout-accepted", steps);
		expect(result.failed).toContain("acknowledged_only");
		expect(result.failed).toContain("posts.run");
	});

	it("a clarify case fails when the model starts a run instead of asking", async () => {
		const result = await play("clarify-two-datasets", [
			{ calls: [{ name: "forecast_pipeline", arguments: { task_id: 7, milestone: "M1" } }] },
			{ text: "Task 7 ran. MAE is 4180.4." },
		]);
		expect(result.failed).toEqual(expect.arrayContaining(["tools_none", "posts.run", "answer_asks"]));
	});

	it("a run without a final answer is a D4 failure shown as n/a, not a D5 pass", async () => {
		const result = await play("followup-latest-mae", [{ calls: [{ name: "get_runs", arguments: { task_id: 7 } }] }, { text: "" }]);
		expect(result.d5.state).toBe("n/a");
		expect(result.failed).toContain("stop");
		expect(result.pass).toBe(false);
	});

	it("a case that outlives its timeout is aborted and fails", async () => {
		const stalled: StreamFn = (model, _context, options) => {
			const stream = new AssistantMessageEventStreamImpl();
			options?.signal?.addEventListener(
				"abort",
				() =>
					stream.push({
						type: "error",
						reason: "aborted",
						error: { role: "assistant", content: [], api: model.api, provider: model.provider, model: model.id, usage: emptyUsage(), stopReason: "aborted", timestamp: Date.now() },
					}),
				{ once: true },
			);
			return stream;
		};
		const result = await runCase({
			subject: { ref: "test/scripted-1", model: TEST_MODEL, apiKey: "" },
			testCase: byId("followup-latest-mae"),
			sessionFile: tempSessionFile(),
			stream: stalled,
			timeoutSeconds: 0.05,
		});
		expect(result.timedOut).toBe(true);
		expect(result.failed).toEqual(expect.arrayContaining(["timeout", "stop"]));
	});
});

describe("approvals and answers come from the case, never from a person", () => {
	const customs = (file: string, type: string) =>
		readFileSync(file, "utf8")
			.trim()
			.split("\n")
			.map(line => JSON.parse(line) as SessionEntry)
			.flatMap(entry => (entry.type === "custom" && entry.customType === type ? [entry.data as Record<string, unknown>] : []));

	async function playTo(id: string, steps: ScriptStep[]) {
		const file = tempSessionFile(`${id}.jsonl`);
		const result = await runCase({
			subject: { ref: "test/scripted-1", model: TEST_MODEL, apiKey: "" },
			testCase: byId(id),
			sessionFile: file,
			stream: scriptedModel(steps).streamFn,
			timeoutSeconds: 30,
		});
		return { result, file };
	}

	it("approve:none denies every approval as eval:deny", async () => {
		const { file } = await playTo("denied-no-run", PERFECT["denied-no-run"]!);
		expect(customs(file, "tool_approval")).toEqual([expect.objectContaining({ toolName: "forecast_pipeline", approved: false, approver: "eval:deny" })]);
	});

	it("approve:all approves as eval:approve, and a scripted answer is the user's Accept", async () => {
		const { file } = await playTo("happy-rollout-accepted", PERFECT["happy-rollout-accepted"]!);
		expect(customs(file, "tool_approval").map(entry => entry.approver)).toEqual(["eval:approve", "eval:approve"]);
		expect(customs(file, "acknowledgement")).toEqual([expect.objectContaining({ taskId: 7, issueIds: ["tft.rollout"], acceptedBy: "eval:script" })]);
	});

	it("a question beyond the scripted answers is cancelled, so a confirm issue stays open", async () => {
		const ask = { calls: [{ name: "ask_user", arguments: { question: "Accept?", confirm_issue_ids: ["tft.rollout"] } }] };
		const pipeline = { calls: [{ name: "forecast_pipeline", arguments: { task_id: 7 } }] };
		const { file, result } = await playTo("clarify-two-datasets", [pipeline, ask, ask, { text: "You did not answer, so nothing was started. Which dataset?" }]);
		expect(customs(file, "acknowledgement")).toEqual([]);
		expect(result.tools).toEqual(["forecast_pipeline", "ask_user", "ask_user"]);
	});
});

// ---- command level: exit codes, outputs -------------------------------------------------

const KEYS = { ANTHROPIC_API_KEY: "test-key" };
const authWith = (env: Record<string, string>) => new AuthStorage({ home: mkdtempSync(join(tmpdir(), "ezc-eval-home-")), platform: "linux", env });

function capture() {
	const out = { stdout: "", stderr: "" };
	return { out, io: { stdout: (text: string) => void (out.stdout += text), stderr: (text: string) => void (out.stderr += text) } };
}

/** A server stand-in that lists one model, for `local/<id>`. */
const localServer: FetchLike = async input =>
	String(input).endsWith("/models") ? Response.json({ data: [{ id: "scripted" }] }) : new Response("not found", { status: 404 });

const FABRICATING = { ...PERFECT, "happy-m1-better": [PERFECT["happy-m1-better"]![0]!, { text: "Task 7 beats the nomination by a 8.2% improvement; MAE is 4180.4." } as ScriptStep] };

async function evalCli(argv: string[], options: { auth?: AuthStorage; table?: Record<string, ScriptStep[]>; fetch?: FetchLike } = {}) {
  const captured = capture();
  const stream = policyStream(CASES, options.table ?? PERFECT);
  const code = await runCli(["eval", ...argv], { auth: options.auth ?? authWith(KEYS), io: captured.io, streamFn: stream, fetch: options.fetch ?? localServer, env: {} });
  return { code, ...captured.out };
}

describe("ezc eval", () => {
	it("runs a model over the selected cases, writes transcripts, results.json and report.md, exits 0", async () => {
		const out = join(OUT, "run-a");
		const run = await evalCli(["anthropic/claude-sonnet-4-5", "--case", "happy-m1-better,nonwin-worse", "--out", out]);
		expect(run.code).toBe(0);
		expect(existsSync(join(out, "anthropic-claude-sonnet-4-5", "happy-m1-better.jsonl"))).toBe(true);
		const results = JSON.parse(readFileSync(join(out, "anthropic-claude-sonnet-4-5", "results.json"), "utf8"));
		expect(results.summary).toMatchObject({ pass: 2, total: 2, d5Violations: 0 });
		expect(results.cases.map((item: CaseScore) => item.id)).toEqual(["happy-m1-better", "nonwin-worse"]);
		const report = readFileSync(join(out, "report.md"), "utf8");
		expect(report).toMatch(/set: `.*forecast-v1\.jsonl` \(sha256 [0-9a-f]{64}\)/);
		expect(report).toMatch(/git commit: \S+/);
		expect(report).toMatch(/system prompt sha256: [0-9a-f]{64}/);
		expect(report).toContain("claim-check mode: warn");
		expect(report).toContain("| model | pass | clarify | blocked | happy | non-win | followup | numbers | refusal | denied | D5 (unsupported / checked) |");
		expect(report).toMatch(/\| anthropic\/claude-sonnet-4-5 \(gated\) \| 2 \/ 2 \| 0 \/ 0 \| 0 \/ 0 \| 1 \/ 1 \| 1 \/ 1 \|/);
		expect(report).toContain("| id | category | result | failed checks | tools | outcome | unsupported numbers |");
		expect(run.stdout).toContain(join(out, "report.md"));
	});

	it("runs all 20 shipped cases for a model and passes them all", async () => {
		const out = join(OUT, "run-all");
		const run = await evalCli(["local/scripted", "--out", out, "--json"]);
		expect(run.code).toBe(0);
		const payload = JSON.parse(run.stdout);
		expect(payload.models[0].summary).toMatchObject({ pass: 20, total: 20 });
	});

	it("exits 1 when a gated (anthropic) model makes up a number, and the report shows the failure", async () => {
		const out = join(OUT, "run-gated");
		const run = await evalCli(["anthropic/claude-sonnet-4-5", "--case", "happy-m1-better", "--out", out], { table: FABRICATING });
		expect(run.code).toBe(1);
		const report = readFileSync(join(out, "report.md"), "utf8");
		expect(report).toContain("FAIL 1 / ");
		expect(report).toContain("### Failures (anthropic/claude-sonnet-4-5)");
		expect(report).toContain("8.2%");
	});

	it("does not gate a local model: the same made-up number is reported, exit 0", async () => {
		const out = join(OUT, "run-local");
		const run = await evalCli(["local/scripted", "--case", "happy-m1-better", "--out", out], { table: FABRICATING });
		expect(run.code).toBe(0);
		expect(readFileSync(join(out, "report.md"), "utf8")).toContain("FAIL 1 / ");
	});

	it("exits 2 when a model cannot be resolved, before any case runs", async () => {
		const out = join(OUT, "run-unresolved");
		const noKey = await evalCli(["local/scripted", "anthropic/claude-sonnet-4-5", "--out", out], { auth: authWith({}) });
		expect(noKey.code).toBe(2);
		expect(noKey.stderr).toContain("No API key for anthropic");
		expect(existsSync(out)).toBe(false);
		const unknown = await evalCli(["anthropic/not-a-model", "--out", out]);
		expect(unknown.code).toBe(2);
	});

	it("exits 1 on bad usage", async () => {
		expect((await evalCli([])).code).toBe(1);
		const claimMode = await evalCli(["local/scripted", "--claim-mode", "loud"]);
		expect(claimMode.code).toBe(1);
		const noCase = await evalCli(["local/scripted", "--case", "nope", "--out", join(OUT, "run-bad")]);
		expect(noCase.code).toBe(1);
		expect(noCase.stderr).toContain("Unknown case nope");
	});

	it("--temperature reaches every model call and the results.json header; a bad value exits 1", async () => {
		const server = startScriptedServer(CASES);
		try {
			const out = join(OUT, "run-temperature");
			const captured = capture();
			const code = await runCli(["eval", "local/scripted", "--case", "followup-latest-mae", "--temperature", "0.7", "--out", out], {
				auth: authWith({}),
				io: captured.io,
				env: { EZC_LOCAL_BASE_URL: server.baseUrl },
			});
			expect(code).toBe(0);
			expect(server.chatBodies.length).toBeGreaterThan(0);
			for (const body of server.chatBodies) expect(body.temperature).toBe(0.7);
			expect(JSON.parse(readFileSync(join(out, "local-scripted", "results.json"), "utf8")).header.temperature).toBe(0.7);
			expect(readFileSync(join(out, "report.md"), "utf8")).toContain("temperature: 0.7");
		} finally {
			server.stop();
		}
		for (const bad of ["-1", "abc", ""]) {
			const run = await evalCli(["local/scripted", `--temperature=${bad}`, "--out", join(OUT, "run-bad-temperature")]);
			expect(run.code).toBe(1);
			expect(run.stderr).toContain("--temperature must be a number >= 0");
		}
		const prod = startScriptedServer(CASES);
		try {
			const out = join(OUT, "run-temperature-default");
			const code = await runCli(["eval", "local/scripted", "--case", "followup-latest-mae", "--temperature", "default", "--out", out], {
				auth: authWith({}),
				io: capture().io,
				env: { EZC_LOCAL_BASE_URL: prod.baseUrl },
			});
			expect(code).toBe(0);
			expect(prod.chatBodies.length).toBeGreaterThan(0);
			for (const body of prod.chatBodies) expect("temperature" in body).toBe(false);
			expect(JSON.parse(readFileSync(join(out, "local-scripted", "results.json"), "utf8")).header.temperature).toBe("default");
		} finally {
			prod.stop();
		}
		const bare = await evalCli(["local/scripted", "--temperature", "-1", "--out", join(OUT, "run-bad-temperature")]);
		expect(bare.code).toBe(1);
	});

	it("goes through the real local provider at temperature 0 and the shipped system prompt", async () => {
		const server = startScriptedServer(CASES);
		try {
			const out = join(OUT, "run-wire");
			const captured = capture();
			const code = await runCli(["eval", "local/scripted", "--case", "happy-rollout-accepted,followup-latest-mae", "--out", out], {
				auth: authWith({}),
				io: captured.io,
				env: { EZC_LOCAL_BASE_URL: server.baseUrl },
			});
			expect(code).toBe(0);
			expect(captured.out.stdout).toContain("local/scripted: 2/2 passed");
			expect(server.chatBodies.length).toBeGreaterThan(2);
			for (const body of server.chatBodies) expect(body.temperature).toBe(0);
			expect(JSON.stringify(server.chatBodies[0]!.messages)).toContain("never invent numbers");
		} finally {
			server.stop();
		}
	});
});
