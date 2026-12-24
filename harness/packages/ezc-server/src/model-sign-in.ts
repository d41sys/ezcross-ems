/**
 * Sign-in to the model account of a local agent (Codex with ChatGPT), shared by every session of this host.
 *
 * The browser opens on the machine that runs the host and the login stays there, so it is only offered to a
 * host nobody else can reach. A shared server has to use an API key.
 */

import type { ModelSignInState } from "@ezcross/ezc-wire";

export interface ModelSignInOptions {
	/** Account name shown to the user, e.g. `ChatGPT`. */
	account: string;
	isSignedIn: () => boolean;
	/** Opens the browser; resolves once the account is stored, stops when aborted. */
	signIn: (signal: AbortSignal) => Promise<void>;
	onChange: () => void;
}

export class ModelSignIn {
	readonly #options: ModelSignInOptions;
	#state: ModelSignInState | undefined;
	#attempt: AbortController | undefined;

	constructor(options: ModelSignInOptions) {
		this.#options = options;
		if (!options.isSignedIn()) this.#state = { account: options.account, status: "required" };
	}

	/** What the user has to do; `undefined` once signed in. */
	get state(): ModelSignInState | undefined {
		return this.#state;
	}

	/** The agent refused the stored account. */
	require(): void {
		if (!this.#state) this.#set({ account: this.#options.account, status: "required" });
	}

	/** Starts a sign-in, replacing one whose browser window the user may have closed. */
	async start(): Promise<void> {
		if (!this.#state) return;
		this.#attempt?.abort();
		const attempt = new AbortController();
		this.#attempt = attempt;
		const { account } = this.#options;
		this.#set({ account, status: "pending" });
		let next: ModelSignInState | undefined;
		try {
			await this.#options.signIn(attempt.signal);
		} catch (error) {
			next = { account, status: "required", error: error instanceof Error ? error.message : String(error) };
		}
		if (this.#attempt !== attempt) return;
		this.#attempt = undefined;
		this.#set(next);
	}

	close(): void {
		this.#attempt?.abort();
		this.#attempt = undefined;
	}

	#set(state: ModelSignInState | undefined): void {
		this.#state = state;
		this.#options.onChange();
	}
}
