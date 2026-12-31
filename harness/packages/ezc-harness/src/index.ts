export * from "./tool.ts";
export * from "./extensions/types.ts";
export { ExtensionRunner } from "./extensions/runner.ts";
export { approvalExtension, LEVEL_POLICY, type ApprovalPolicy } from "./extensions/builtin/approval.ts";
export {
	ACK_IGNORED_ENTRY,
	ACKNOWLEDGEMENT_ENTRY,
	acknowledgementsExtension,
	type AckIgnoredData,
	type AcknowledgementData,
	type AcknowledgementResetData,
} from "./extensions/builtin/acknowledgements.ts";
export {
	loopGuardExtension,
	loopRedirectText,
	ToolCallLoopGuard,
	type RepeatedToolCallDetection,
	type ToolCallLoopGuardOptions,
} from "./extensions/builtin/loop-guard.ts";
export { budgetExtension, type BudgetLimits, type BudgetUsage } from "./extensions/builtin/budget.ts";
export {
	EVICTED_PREFIX,
	evictStaleToolResults,
	toolResultEvictionExtension,
	type ToolResultEvictionResult,
} from "./extensions/builtin/tool-result-eviction.ts";
export { untrustedTextExtension, wrapUntrusted } from "./extensions/builtin/untrusted-text.ts";
export {
	CLAIM_UNRESOLVED_ENTRY,
	CLAIM_UNSUPPORTED_ENTRY,
	checkClaims,
	claimCheckExtension,
	claimCheckTranscript,
	claimCorrectionText,
	finalAnswerText,
	type ClaimCheckMode,
	type ClaimCheckOptions,
	type ClaimCheckReport,
	type TranscriptClaimCheck,
	type TranscriptClaimReport,
	type UnsupportedNumber,
} from "./extensions/builtin/claim-check.ts";
export {
	collectValues,
	extractNumbers,
	isSupported,
	isTrivial,
	type NumberCandidate,
	type NumberToken,
} from "./extensions/builtin/claim-numbers.ts";
export {
	DEFAULT_ACTION_PATTERNS,
	findActionClaims,
	SHORT_CIRCUIT_STEER_ENTRY,
	SHORT_CIRCUIT_VIOLATION_ENTRY,
	shortCircuitExtension,
	shortCircuitText,
	type ActionClaim,
	type ShortCircuitOptions,
} from "./extensions/builtin/short-circuit.ts";
export * from "./session/session-log.ts";
export * from "./session/audit-sink.ts";
export {
	AgentSession,
	SessionBusyError,
	type AgentSessionEvent,
	type AgentSessionEventListener,
	type AuditStatusEvent,
	type AgentSessionOptions,
	type ResumeOptions,
	type SessionOutcomeEvent,
} from "./session/agent-session.ts";
export * from "./ems/backend.ts";
export * from "./ems/preflight.ts";
export * from "./ems/fixture-backend.ts";
export { experimentTools, type ExperimentToolDeps } from "./ems/experiment-tools.ts";
export { forecastTools, type ForecastToolDeps } from "./ems/forecast-tools.ts";
export {
	CancelJobInputSchema,
	GetJobStatusInputSchema,
	JobCancelToolOutputSchema,
	JobKindSchema,
	JobStatusSchema,
	JobToolOutputSchema,
	jobTools,
	StartJobInputSchema,
	type CancelJobToolInput,
	type GetJobStatusToolInput,
	type JobCancelToolOutput,
	type JobToolDeps,
	type JobToolOutput,
	type StartJobToolInput,
} from "./ems/job-tools.ts";
export { regulationTools, type RegulationToolDeps } from "./ems/regulation-tools.ts";
export { paperTools, type PaperToolDeps } from "./ems/paper-tools.ts";
export {
	assertToolManifestMatches,
	canonicalJson,
	computeToolManifest,
	CURATED_API_TOOL_LEVELS,
	CURATED_API_TOOL_NAMES,
	CURATED_SESSION_TOOL_LEVELS,
	CURATED_SESSION_TOOL_MANIFEST,
	CURATED_SESSION_TOOL_NAMES,
	CURATED_TOOL_MANIFEST,
	curatedEmsTools,
	diffToolManifests,
	ToolManifestDriftError,
	toolManifestExtension,
	validateToolContracts,
	type CuratedEmsToolDeps,
	type ToolManifest,
	type ToolManifestDiff,
	type ToolManifestEntry,
	type ToolManifestSchemaChange,
} from "./ems/tool-manifest.ts";
export { ANSWER_GUIDANCE } from "./ems/guidance.ts";
export { ACCEPT_OPTION, ASK_USER_GUIDANCE, askUserTool, DECLINE_OPTION, type AskUserDeps, type AskUserDetails } from "./ems/ask-user.ts";
