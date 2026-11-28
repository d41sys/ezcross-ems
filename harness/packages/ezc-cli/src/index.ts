/**
 * @ezcross/ezc-cli — terminal client for the ezcross-ems agent harness.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent CLI surface — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

export { parseArgv, parseModelRef, flagBool, flagString, BOOLEAN_FLAGS } from "./args.ts";
export { runCli, type CliDeps } from "./cli.ts";
export { COMMANDS, isSubcommand, rootHelp } from "./cli-commands.ts";
export { GATED_PROVIDER, runEvalCommand, type EvalCommandOptions } from "./eval-cmd.ts";
export { runLoginCommand, runLogoutCommand } from "./login.ts";
export { runModelsCommand, renderModelsTable, resolveModelOrExit } from "./models-cmd.ts";
export { runPrintMode } from "./print-mode.ts";
export { runInteractiveMode } from "./interactive-mode.ts";
export { createCliSession, builtinExtensions, DEFAULT_SYSTEM_PROMPT } from "./session-factory.ts";
export { resolveBackendToken, DEFAULT_BACKEND_URL } from "./backend-auth.ts";
export { createIo } from "./io.ts";
export { createSessionRenderer } from "./render.ts";
