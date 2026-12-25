import { describe, expect, it } from "bun:test";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
	type AgentEvent,
	type ClientFrame,
	decodeClientFrame,
	decodeFrame,
	decodeHostFrame,
	decodeNdjsonBuffer,
	encodeFrame,
	encodeNdjsonLine,
	type HostFrame,
	isClientFrameTag,
	isHostFrameTag,
	NdjsonDecoder,
	WIRE_PROTO,
	type WireFrame,
} from "../src/index.ts";

interface RecordedSessionEntry {
	id: string;
	file: string;
	description: string;
	frameCount: number;
	clientFrameCount: number;
	hostFrameCount: number;
	sha256: string;
}

interface RecordedSessionManifest {
	wireProtocolVersion: number;
	typesSource: {
		path: string;
		sha256: string;
	};
	coverage: {
		clientFrameTypes: string[];
		hostFrameTypes: string[];
		agentEventTypes: string[];
	};
	sessions: RecordedSessionEntry[];
}

const SESSIONS_DIR = new URL("./fixtures/recorded-sessions/", import.meta.url);
const MANIFEST_URL = new URL("./fixtures/recorded-sessions/MANIFEST.json", import.meta.url);
const TYPES_URL = new URL("../src/types.ts", import.meta.url);

// Compile-time exhaustiveness guards: adding a new variant to src/types.ts
// causes tsc --noEmit to fail here until the frozen corpus covers it too.
const ALL_CLIENT_FRAME_TAGS: Record<ClientFrame["t"], true> = {
	hello: true,
	prompt: true,
	approve: true,
	deny: true,
	abort: true,
	steer: true,
	followUp: true,
	answer: true,
	new_session: true,
	sign_in: true,
	set_model: true,
};

const ALL_HOST_FRAME_TAGS: Record<HostFrame["t"], true> = {
	welcome: true,
	event: true,
	state: true,
	"approval-request": true,
	"approval-end": true,
	"question-request": true,
	"question-end": true,
	snapshot: true,
	outcome: true,
	error: true,
	bye: true,
};

const ALL_AGENT_EVENT_TYPES: Record<AgentEvent["type"], true> = {
	agent_start: true,
	agent_end: true,
	turn_start: true,
	turn_end: true,
	message_start: true,
	message_update: true,
	message_end: true,
	tool_execution_start: true,
	tool_execution_update: true,
	tool_execution_end: true,
	notice: true,
};

function sha256(content: Buffer | string): string {
	return createHash("sha256").update(content).digest("hex");
}

function canonicalJson(value: unknown): string {
	if (value === null || typeof value !== "object") {
		return JSON.stringify(value);
	}
	if (Array.isArray(value)) {
		return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
	}
	const entries = Object.entries(value as Record<string, unknown>)
		.filter(([, v]) => v !== undefined)
		.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
	return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${canonicalJson(v)}`).join(",")}}`;
}

function readManifest(): RecordedSessionManifest {
	return JSON.parse(readFileSync(MANIFEST_URL, "utf8")) as RecordedSessionManifest;
}

function readSessionText(file: string): string {
	return readFileSync(new URL(file, SESSIONS_DIR), "utf8");
}

function decodeChunkedBytes(rawUtf8: Buffer, chunkSize: number): WireFrame[] {
	const textDecoder = new TextDecoder("utf-8", { fatal: true });
	const ndjsonDecoder = new NdjsonDecoder();
	const frames: WireFrame[] = [];
	for (let offset = 0; offset < rawUtf8.length; offset += chunkSize) {
		const slice = rawUtf8.subarray(offset, Math.min(offset + chunkSize, rawUtf8.length));
		const chunk = textDecoder.decode(slice, { stream: true });
		if (chunk.length > 0) {
			frames.push(...ndjsonDecoder.push(chunk));
		}
	}
	const tail = textDecoder.decode();
	if (tail.length > 0) {
		frames.push(...ndjsonDecoder.push(tail));
	}
	const flushed = ndjsonDecoder.flush();
	if (flushed !== null) {
		frames.push(flushed);
	}
	expect(ndjsonDecoder.carry).toBe("");
	return frames;
}

const manifest = readManifest();

describe("recorded workbench-to-agent stream manifest & protocol pin", () => {
	it("pins the active WIRE_PROTO and exact SHA-256 of harness/packages/ezc-wire/src/types.ts", () => {
		expect(manifest.wireProtocolVersion).toBe(WIRE_PROTO);
		expect(manifest.typesSource.path).toBe("harness/packages/ezc-wire/src/types.ts");
		expect(manifest.typesSource.sha256).toBe(sha256(readFileSync(TYPES_URL)));
	});

	it("pins every recorded .ndjson file in recorded-sessions/ with exact SHA-256 and counts", () => {
		const filesOnDisk = readdirSync(fileURLToPath(SESSIONS_DIR))
			.filter((name) => name.endsWith(".ndjson"))
			.sort();
		const manifestFiles = manifest.sessions.map((s) => s.file).sort();
		expect(filesOnDisk).toEqual(manifestFiles);

		for (const session of manifest.sessions) {
			const raw = readSessionText(session.file);
			expect(raw.endsWith("\n")).toBe(true);
			expect(sha256(raw)).toBe(session.sha256);

			const lines = raw.trimEnd().split("\n");
			expect(lines).toHaveLength(session.frameCount);

			let clientCount = 0;
			let hostCount = 0;
			for (const line of lines) {
				const frame = decodeFrame(line);
				if (isClientFrameTag(frame.t)) clientCount++;
				else if (isHostFrameTag(frame.t)) hostCount++;
			}
			expect(clientCount).toBe(session.clientFrameCount);
			expect(hostCount).toBe(session.hostFrameCount);
		}
	});

	it("covers every ClientFrame, HostFrame, and AgentEvent variant declared in src/types.ts", () => {
		const seenClient = new Set<string>();
		const seenHost = new Set<string>();
		const seenEvents = new Set<string>();

		for (const session of manifest.sessions) {
			const frames = decodeNdjsonBuffer(readSessionText(session.file), "any");
			for (const frame of frames) {
				if (isClientFrameTag(frame.t)) {
					seenClient.add(frame.t);
				} else if (isHostFrameTag(frame.t)) {
					seenHost.add(frame.t);
					if (frame.t === "event") {
						seenEvents.add(frame.event.type);
					}
				}
			}
		}

		const expectedClient = Object.keys(ALL_CLIENT_FRAME_TAGS).sort();
		const expectedHost = Object.keys(ALL_HOST_FRAME_TAGS).sort();
		const expectedEvents = Object.keys(ALL_AGENT_EVENT_TYPES).sort();

		expect([...seenClient].sort()).toEqual(expectedClient);
		expect([...seenHost].sort()).toEqual(expectedHost);
		expect([...seenEvents].sort()).toEqual(expectedEvents);

		expect([...manifest.coverage.clientFrameTypes].sort()).toEqual(expectedClient);
		expect([...manifest.coverage.hostFrameTypes].sort()).toEqual(expectedHost);
		expect([...manifest.coverage.agentEventTypes].sort()).toEqual(expectedEvents);
	});
});

describe.each(manifest.sessions)("frozen recorded session replay: $id", (session) => {
	const rawText = readSessionText(session.file);
	const rawBytes = Buffer.from(rawText, "utf8");
	const lines = rawText.trimEnd().split("\n");

	it("round-trips every client and host line with zero byte or canonical-JSON differences", () => {
		const reencodedLines: string[] = [];

		for (const line of lines) {
			const parsed = JSON.parse(line) as { t: string };
			const decoded: WireFrame = isClientFrameTag(parsed.t)
				? decodeClientFrame(line)
				: decodeHostFrame(line);

			// Direction isolation: client frames are rejected by host decoder and vice versa.
			if (isClientFrameTag(parsed.t)) {
				expect(() => decodeHostFrame(line)).toThrow();
			} else {
				expect(() => decodeClientFrame(line)).toThrow();
			}

			expect(decodeFrame(line)).toEqual(decoded);

			const reencoded = encodeFrame(decoded);
			expect(reencoded).toBe(line);
			expect(canonicalJson(decoded)).toBe(canonicalJson(parsed));
			reencodedLines.push(encodeNdjsonLine(decoded));
		}

		expect(reencodedLines.join("")).toBe(rawText);
	});

	it("replays identically across full-buffer decode and arbitrary chunked byte splits", () => {
		const cleanRunA = decodeNdjsonBuffer(rawText, "any");
		const cleanRunB = decodeNdjsonBuffer(rawText, "any");
		expect(cleanRunB).toEqual(cleanRunA);
		expect(cleanRunA).toHaveLength(session.frameCount);

		for (const chunkSize of [1, 7, 37, 128]) {
			const chunked = decodeChunkedBytes(rawBytes, chunkSize);
			expect(chunked).toEqual(cleanRunA);
		}
	});
});
