#!/usr/bin/env bun
/**
 * `ezc` binary entrypoint.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent cli.ts entry —
 * MIT License Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-cli; no omp source copied verbatim.
 */

import { runCli } from "./cli.ts";

const code = await runCli(process.argv.slice(2));
process.exit(code);
