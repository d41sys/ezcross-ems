/**
 * `bun run src/cli.ts` — boot the WebSocket host and log the bound port.
 *
 * Design adapted from oh-my-pi (omp) packages/coding-agent modes/rpc — MIT License
 * Copyright (c) 2025 Mario Zechner / Copyright (c) 2025-2026 Can Bölük /
 * Copyright (c) 2026 Stencil Labs, Inc.
 * Rewritten for @ezcross/ezc-server; no omp source copied verbatim.
 */

import { startServer } from "./host.ts";
import { loadConfig } from "./config.ts";

function main(): void {
	const config = loadConfig();
	const server = startServer(config);
	console.log(`ezc-server listening on ${server.url} (port ${server.port})`);
	console.log(`backend=${config.backendUrl} model=${config.modelRef} devRedeem=${config.devRedeem}`);
	for (const signal of ["SIGINT", "SIGTERM"] as const) {
		process.once(signal, () => {
			server.stop();
			process.exit(0);
		});
	}
}

main();
