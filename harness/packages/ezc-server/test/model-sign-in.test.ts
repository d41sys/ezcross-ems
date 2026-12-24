import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import type { HostFrame, ModelSignInState } from "@ezcross/ezc-wire";
import { ModelSignIn } from "../src/model-sign-in.ts";
import { bootTestServer, TestClient } from "./helpers.ts";

const stateFrame = (f: HostFrame) => f.t === "state";

describe("ModelSignIn", () => {
	let states: Array<ModelSignInState | undefined>;
	let attempts: Array<{ signal: AbortSignal; resolve: () => void; reject: (error: Error) => void }>;
	let signIn: ModelSignIn;
	beforeEach(() => {
		states = [];
		attempts = [];
		signIn = new ModelSignIn({
			account: "ChatGPT",
			isSignedIn: () => false,
			signIn: signal => {
				const { promise, resolve, reject } = Promise.withResolvers<void>();
				signal.addEventListener("abort", () => reject(new Error("stopped")));
				attempts.push({ signal, resolve, reject });
				return promise;
			},
			onChange: () => states.push(signIn.state),
		});
	});

	it("goes from required to pending to nothing left to do", async () => {
		expect(signIn.state).toEqual({ account: "ChatGPT", status: "required" });
		const done = signIn.start();
		attempts[0]!.resolve();
		await done;
		expect(states).toEqual([{ account: "ChatGPT", status: "pending" }, undefined]);
	});

	it("says why it failed and can be tried again", async () => {
		const failed = signIn.start();
		attempts[0]!.reject(new Error("denied"));
		await failed;
		expect(signIn.state).toEqual({ account: "ChatGPT", status: "required", error: "denied" });
		const done = signIn.start();
		attempts[1]!.resolve();
		await done;
		expect(signIn.state).toBeUndefined();
	});

	it("a second click replaces the first attempt without reporting it as failed", async () => {
		const first = signIn.start();
		const second = signIn.start();
		await first;
		expect(attempts[0]!.signal.aborted).toBe(true);
		expect(signIn.state).toEqual({ account: "ChatGPT", status: "pending" });
		attempts[1]!.resolve();
		await second;
		expect(signIn.state).toBeUndefined();
	});

	it("comes back when the agent refuses the stored account", async () => {
		const done = signIn.start();
		attempts[0]!.resolve();
		await done;
		signIn.require();
		expect(signIn.state?.status).toBe("required");
	});
});

describe("sign_in frame", () => {
	let stop: (() => void) | undefined;
	afterEach(() => stop?.());

	it("is refused when the model has no sign-in", async () => {
		const server = await bootTestServer();
		stop = () => server.stop();
		const client = await TestClient.connect(server.url);
		client.hello("tkt");
		const welcome = await client.expect("welcome");
		expect(welcome.t === "welcome" && welcome.state?.signIn).toBeUndefined();
		client.send({ t: "sign_in" });
		const frames = await client.collectUntil(f => f.t === "error" || stateFrame(f));
		expect(frames.at(-1)).toMatchObject({ t: "error", code: "sign_in_unavailable" });
		client.close();
	});
});
