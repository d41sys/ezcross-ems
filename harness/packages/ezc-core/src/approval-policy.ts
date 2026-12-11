/**
 * Core-owned tool approval policy for @ezcross/ezc-core.
 *
 * Security invariant: approval mode is resolved solely from the agent core's
 * policy using the canonical tool name and validated arguments. Untrusted
 * metadata attached to an AgentTool definition (such as readOnly/safe/approval
 * flags) is never accepted or consulted.
 */

export type CoreApprovalMode = "allow" | "ask" | "deny";

export const DEFAULT_CORE_APPROVAL_MODE: CoreApprovalMode = "ask";

export const MISSING_APPROVAL_HANDLER_REASON =
	"Approval required by agent core policy but no approval handler is configured";

export interface CoreApprovalRule {
	/** Canonical tool name this rule matches (exact string equality). */
	toolName: string;
	/** Approval mode to enforce when the rule matches. */
	mode: CoreApprovalMode;
	/** Optional predicate evaluated against schema-validated tool arguments. */
	when?: (args: Readonly<Record<string, unknown>>) => boolean;
	/** Optional reason surfaced in approval prompts, denial errors, and audit records. */
	reason?: string;
}

export interface CoreApprovalPolicy {
	/**
	 * Fallback mode for any tool not matched by `rules`, `tools`, or `resolve`.
	 * Defaults to `"ask"` (fail-closed).
	 */
	defaultMode?: CoreApprovalMode;
	/** Static approval table keyed by canonical tool name. */
	tools?: Readonly<Record<string, CoreApprovalMode>>;
	/** Ordered argument-aware rules evaluated before `tools` and `resolve`. */
	rules?: readonly CoreApprovalRule[];
	/**
	 * Optional policy-owned dynamic resolver keyed only by canonical tool name
	 * and validated arguments (never receives the AgentTool definition).
	 */
	resolve?: (
		toolName: string,
		args: Readonly<Record<string, unknown>>,
	) => CoreApprovalMode | undefined;
}

export interface ToolApprovalResolution {
	mode: CoreApprovalMode;
	matchedBy: "rule" | "table" | "resolver" | "default";
	reason?: string;
}

export interface ToolApprovalRequest {
	toolCallId: string;
	toolName: string;
	args: Readonly<Record<string, unknown>>;
	mode: "ask";
	reason?: string;
	sessionId?: string;
}

export interface ApprovalDecision {
	approved: boolean;
	reason?: string;
	decidedBy?: string;
}

export type ApprovalHandler = (
	req: ToolApprovalRequest,
	signal?: AbortSignal,
) => Promise<ApprovalDecision> | ApprovalDecision;

export type ToolApprovalOutcome =
	| "allowed_by_policy"
	| "denied_by_policy"
	| "approved"
	| "denied"
	| "missing_handler"
	| "handler_error"
	| "aborted";

export interface ToolApprovalAuditRecord {
	toolCallId: string;
	toolName: string;
	args: Readonly<Record<string, unknown>>;
	policyMode: CoreApprovalMode;
	outcome: ToolApprovalOutcome;
	approved: boolean;
	reason?: string;
	decidedBy?: string;
	timestamp: number;
}

function isCoreApprovalMode(value: unknown): value is CoreApprovalMode {
	return value === "allow" || value === "ask" || value === "deny";
}

function failClosedMode(policy: CoreApprovalPolicy): CoreApprovalMode {
	return policy.defaultMode === "deny" ? "deny" : DEFAULT_CORE_APPROVAL_MODE;
}

function resolvedDefaultMode(policy: CoreApprovalPolicy): CoreApprovalMode {
	return isCoreApprovalMode(policy.defaultMode) ? policy.defaultMode : DEFAULT_CORE_APPROVAL_MODE;
}

/**
 * Resolve the effective approval mode and provenance for a tool call using
 * ONLY the core-owned policy, canonical tool name, and validated arguments.
 */
export function resolveToolApproval(
	policy: CoreApprovalPolicy,
	toolName: string,
	args: Readonly<Record<string, unknown>>,
): ToolApprovalResolution {
	if (policy.rules) {
		for (const rule of policy.rules) {
			if (rule.toolName !== toolName) continue;
			if (rule.when) {
				let matched = false;
				try {
					matched = rule.when(args) === true;
				} catch {
					// Rule predicate threw: fail closed, never silently allow.
					return {
						mode: failClosedMode(policy),
						matchedBy: "rule",
						reason: rule.reason ?? `Approval rule predicate failed for tool "${toolName}"`,
					};
				}
				if (!matched) continue;
			}
			const mode = isCoreApprovalMode(rule.mode) ? rule.mode : failClosedMode(policy);
			return { mode, matchedBy: "rule", reason: rule.reason };
		}
	}

	if (policy.tools && Object.prototype.hasOwnProperty.call(policy.tools, toolName)) {
		const rawMode = policy.tools[toolName];
		const mode = isCoreApprovalMode(rawMode) ? rawMode : failClosedMode(policy);
		return { mode, matchedBy: "table" };
	}

	if (policy.resolve) {
		let resolved: CoreApprovalMode | undefined;
		try {
			resolved = policy.resolve(toolName, args);
		} catch {
			return {
				mode: failClosedMode(policy),
				matchedBy: "resolver",
				reason: `Approval policy resolver failed for tool "${toolName}"`,
			};
		}
		if (resolved !== undefined) {
			const mode = isCoreApprovalMode(resolved) ? resolved : failClosedMode(policy);
			return { mode, matchedBy: "resolver" };
		}
	}

	return { mode: resolvedDefaultMode(policy), matchedBy: "default" };
}

/**
 * Resolve the approval mode for a tool call from core policy alone.
 * Intentionally does NOT accept an AgentTool object.
 */
export function resolveToolApprovalMode(
	policy: CoreApprovalPolicy,
	toolName: string,
	args: Readonly<Record<string, unknown>>,
): CoreApprovalMode {
	return resolveToolApproval(policy, toolName, args).mode;
}
