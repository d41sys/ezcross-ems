/**
 * Which model answers: the list the host's agent offers, shared by all users, and each user's pick from it.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import type { AcpModelList } from "@ezcross/ezc-ai";
import type { ModelOption } from "@ezcross/ezc-wire";

export interface PickedModel {
	id: string;
	/** Reasoning level; unset leaves it to the model. */
	level?: string;
}

export class ModelCatalog {
	readonly #fetch: () => Promise<AcpModelList>;
	readonly #onChange: () => void;
	#list: AcpModelList | undefined;
	#loading = false;

	constructor(fetch: () => Promise<AcpModelList>, onChange: () => void) {
		this.#fetch = fetch;
		this.#onChange = onChange;
	}

	get list(): AcpModelList | undefined {
		return this.#list;
	}

	/** The account is gone; the next one may offer other models. */
	clear(): void {
		this.#list = undefined;
	}

	/** Loads the list once; after a failure the next call tries again. */
	async load(): Promise<void> {
		if (this.#list || this.#loading) return;
		this.#loading = true;
		try {
			const list = await this.#fetch();
			if (list.models.length > 0) this.#list = list;
		} catch (error) {
			// The agent still works on its default model, and says itself what is wrong when it is asked something.
			console.warn("ezc-server: could not list models:", error instanceof Error ? error.message : error);
		} finally {
			this.#loading = false;
		}
		if (this.#list) this.#onChange();
	}
}

/** One user's pick, kept in `file` so it survives a restart. */
export class ModelChoice {
	readonly #catalog: ModelCatalog;
	readonly #file: string;
	#saved: PickedModel | undefined;

	constructor(catalog: ModelCatalog, file: string) {
		this.#catalog = catalog;
		this.#file = file;
		this.#saved = readPick(file);
	}

	get models(): ModelOption[] | undefined {
		return this.#catalog.list?.models;
	}

	/** The model in use. Before the list is there, a saved pick is trusted: the agent ignores one it does not know. */
	get current(): PickedModel | undefined {
		const list = this.#catalog.list;
		if (!list) return this.#saved;
		return this.#saved && this.#option(this.#saved.id) ? this.#saved : list.current;
	}

	/** Returns false for a model or level the list does not have. */
	pick(id: string, level?: string): boolean {
		const option = this.#option(id);
		const offers = (wanted: string | undefined) => option?.levels.some(candidate => candidate.id === wanted) ?? false;
		if (!option || (level !== undefined && !offers(level))) return false;
		const next = level ?? this.current?.level;
		this.#saved = { id, ...(next !== undefined && offers(next) ? { level: next } : {}) };
		mkdirSync(dirname(this.#file), { recursive: true });
		writeFileSync(this.#file, JSON.stringify(this.#saved));
		return true;
	}

	#option(id: string): ModelOption | undefined {
		return this.models?.find(model => model.id === id);
	}
}

function readPick(file: string): PickedModel | undefined {
	if (!existsSync(file)) return undefined;
	try {
		const { id, level } = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
		return typeof id === "string" ? { id, ...(typeof level === "string" ? { level } : {}) } : undefined;
	} catch {
		// A half-written file costs the user one click, not the session.
		return undefined;
	}
}
