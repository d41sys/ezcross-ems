/**
 * The agents the ACP provider can borrow a model from, and how each one is locked down.
 *
 * Every agent gets our MCP tools and none of its own. Anything it starts outside our MCP server ends the run
 * (see `acp.ts`), so a changed agent fails closed instead of acting on this machine. The one exception is a
 * lookup that cannot be switched off and only reads our server (`isServerLookup`).
 */

import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { record } from "../utils/record.ts";

export const MCP_SERVER = "ems";

export type AcpAgentId = "omp" | "codex" | "claude-code";

/** What one process is started with. `dir` is an empty private directory, removed with the process. */
export interface AcpLaunchContext {
	model: string;
	system: string;
	dir: string;
}

export interface AcpAgentProfile {
	/** Provider part of `EZC_MODEL`. */
	id: AcpAgentId;
	/** Name used in messages to the user. */
	name: string;
	command: readonly string[];
	/** Arguments and environment changes; `undefined` removes a variable. */
	launch(context: AcpLaunchContext): { args?: string[]; env?: Record<string, string | undefined> };
	/** `_meta` for `session/new`. */
	sessionMeta?(context: AcpLaunchContext): Record<string, unknown>;
	/** Session mode to set explicitly, so the user's own default never applies. */
	mode?: string;
	/** The user may pick from the agent's own model list in the app. */
	offersModels?: boolean;
	/** Reasoning levels not offered, because they rely on abilities switched off here. */
	hiddenLevels?: readonly string[];
	/** Whether an announced tool call goes to our MCP server. */
	isOurTool(update: Record<string, unknown>): boolean;
	/** Whether it is the agent's own read of what our MCP server offers. It never reaches the harness as a tool call. */
	isServerLookup?(update: Record<string, unknown>): boolean;
	/** What to do when the command does not exist. */
	install: string;
	/** What to do when the agent has no account. */
	signInHint: string;
	/** Sign-in the app itself may start. */
	signIn?: { methodId: string; account: string; isSignedIn(): boolean };
}

/** `default` leaves the choice to the agent. */
const chosen = (model: string): string | undefined => (model === "default" ? undefined : model);

/**
 * `modelFallback: false`: otherwise omp answers a failed request with another vendor's model, and lab data goes
 * to a company the user did not choose. Magic keywords change the prompt behind the user's back.
 */
const OMP_CONFIG = "retry:\n  modelFallback: false\nmagicKeywords:\n  enabled: false\n";

export const ompAgent: AcpAgentProfile = {
	id: "omp",
	name: "omp",
	command: ["omp", "acp"],
	launch({ model, system, dir }) {
		const config = join(dir, "omp.yml");
		writeFileSync(config, OMP_CONFIG);
		return {
			args: [
				// None of omp's own tools, and none of the user's extensions, memories, rules or context files.
				"--no-tools",
				"--no-lsp",
				"--no-skills",
				"--no-rules",
				"--no-context-files",
				"--no-session",
				"--no-title",
				"--offline",
				// The harness asks the user; omp only has to confirm that the call is one of ours.
				"--approval-mode",
				"always-ask",
				"--thinking",
				"medium",
				"--config",
				config,
				"--model",
				model,
				"--system-prompt",
				system,
			],
			// No timeout: a tool call may wait for the user's approval for as long as it takes.
			env: { OMP_MCP_TIMEOUT_MS: "0" },
		};
	},
	isOurTool: update => String(update.name ?? update.title).startsWith(`mcp__${MCP_SERVER}_`),
	install: "Install omp and sign in, or set EZC_MODEL to another model.",
	signInHint: 'run "omp login" in a terminal, then send again',
};

/** Codex adds these as soon as it has an MCP server, with no switch to turn them off (openai/codex#6049). */
const CODEX_SERVER_LOOKUPS = ["list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"];

/** Tool calls may wait for the user's approval; Codex has no "never", so a day. */
const CODEX_TOOL_TIMEOUT_S = 86_400;

const CODEX_FEATURES_OFF = [
	"apps",
	"browser_use",
	"computer_use",
	"goals",
	"hooks",
	"image_generation",
	"in_app_browser",
	"model_catalog_in_context",
	"model_catalog_lookup",
	"multi_agent",
	"multi_agent_v2",
	"plugins",
	"remote_plugin",
	"send_message_to_user_async",
	"shell_tool",
	"skill_mcp_dependency_install",
	"sleep_tool",
	"tool_suggest",
	"unified_exec",
	"view_image",
	"workspace_dependencies",
];

function codexConfig({ model, dir }: AcpLaunchContext): Record<string, unknown> {
	return {
		...(chosen(model) ? { model } : {}),
		// Replaces Codex's own instructions; the other switches drop what it would add around them.
		model_instructions_file: join(dir, "instructions.md"),
		include_permissions_instructions: false,
		include_environment_context: false,
		include_collaboration_mode_instructions: false,
		include_apps_instructions: false,
		project_doc_max_bytes: 0,
		skills: { include_instructions: false, bundled: { enabled: false } },
		cli_auth_credentials_store: "file",
		history: { persistence: "none" },
		web_search: "disabled",
		agents: { enabled: false },
		orchestrator: { mcp: { enabled: false }, skills: { enabled: false } },
		tools: { experimental_request_user_input: { enabled: false }, update_plan: { enabled: false } },
		mcp_servers: { [MCP_SERVER]: { tool_timeout_sec: CODEX_TOOL_TIMEOUT_S, startup_timeout_sec: 30 } },
		features: {
			...Object.fromEntries(CODEX_FEATURES_OFF.map(feature => [feature, false])),
			// Our tools are called directly. Inside a Codex script a call that waits for approval makes the model poll.
			code_mode: { enabled: false, direct_only_tool_namespaces: [`mcp__${MCP_SERVER}`] },
		},
	};
}

/**
 * Codex in a home of its own: the user's `~/.codex` may hold MCP servers that run code without asking, and
 * sharing its login file would let one of the two rotate the other's token away.
 */
export function codexAgent(home: string = join(homedir(), ".ezcross-agent", "codex")): AcpAgentProfile {
	return {
		id: "codex",
		name: "Codex",
		command: [process.execPath, "x", "@agentclientprotocol/codex-acp@2.18.0"],
		launch(context) {
			mkdirSync(home, { recursive: true, mode: 0o700 });
			writeFileSync(join(context.dir, "instructions.md"), context.system);
			return {
				env: {
					CODEX_HOME: home,
					CODEX_CONFIG: JSON.stringify(codexConfig(context)),
					INITIAL_AGENT_MODE: "read-only",
					// Only the account signed in here pays: never a key or provider that happens to be in the environment.
					OPENAI_API_KEY: undefined,
					CODEX_API_KEY: undefined,
					CODEX_ACCESS_TOKEN: undefined,
					DEFAULT_AUTH_REQUEST: undefined,
					MODEL_PROVIDER: undefined,
				},
			};
		},
		sessionMeta: () => ({ codex: { ephemeral: true }, mcpStartupAwaitTimeoutMs: 10_000 }),
		mode: "read-only",
		offersModels: true,
		// "ultra" hands work to sub-agents and "persistent" keeps going on its own.
		hiddenLevels: ["ultra", "persistent"],
		isOurTool: update => record(update._meta).is_mcp_tool_call === true && record(update.rawInput).server === MCP_SERVER,
		isServerLookup(update) {
			const { server, tool } = record(update.rawInput);
			// Codex puts its own name where the model named no server.
			const known = server === "codex" || server === MCP_SERVER;
			return record(update._meta).is_mcp_tool_call === true && known && CODEX_SERVER_LOOKUPS.includes(String(tool));
		},
		install: "Reinstall the agent server (bun install in harness/).",
		signInHint: "sign in with ChatGPT, then send again",
		signIn: { methodId: "chat-gpt", account: "ChatGPT", isSignedIn: () => existsSync(join(home, "auth.json")) },
	};
}

/** The user's own Claude Code, with the login it already has. The app never offers a Claude sign-in. */
export const claudeCodeAgent: AcpAgentProfile = {
	id: "claude-code",
	name: "Claude Code",
	command: [process.execPath, "x", "@agentclientprotocol/claude-agent-acp@0.119.2"],
	launch({ model }) {
		const executable = process.env.CLAUDE_CODE_EXECUTABLE ?? Bun.which("claude");
		if (!executable) throw new Error("Claude Code was not found. Install it and sign in, or set EZC_MODEL to another model.");
		return { env: { CLAUDE_CODE_EXECUTABLE: executable, ANTHROPIC_MODEL: chosen(model), MCP_TOOL_TIMEOUT: "86400000" } };
	},
	sessionMeta: ({ system }) => ({
		systemPrompt: system,
		claudeCode: { options: { tools: [], settingSources: [], strictMcpConfig: true } },
	}),
	// The user's settings may default to a mode that skips asking.
	mode: "default",
	offersModels: true,
	isOurTool: update => String(record(record(update._meta).claudeCode).toolName).startsWith(`mcp__${MCP_SERVER}__`),
	install: "Reinstall the agent server (bun install in harness/).",
	signInHint: 'run "claude" in a terminal and sign in, then send again',
};

/** The agent behind a provider name, or `undefined` when that provider is a plain model API. */
export function acpAgentFor(provider: string): AcpAgentProfile | undefined {
	switch (provider) {
		case "omp":
			return ompAgent;
		case "codex":
			return codexAgent();
		case "claude-code":
			return claudeCodeAgent;
		default:
			return undefined;
	}
}
