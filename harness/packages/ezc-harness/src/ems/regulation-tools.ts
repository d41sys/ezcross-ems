/**
 * EU-law retrieval tool. Wraps `POST /regulation/search` (ragkit, retrieval only):
 * the agent's own model writes the answer from the returned articles and cites them.
 * Same wiring as the forecast tools: the user's bearer token, a typed backend client,
 * a 404 as `not_found`, other 4xx as `refused`, anything else as `failed`.
 */

import { Type } from "@sinclair/typebox";
import { defineTool, type EzcTool } from "../tool.ts";
import type { BackendClient } from "./backend.ts";
import { backendFailure } from "./forecast-tools.ts";

export interface RegulationToolDeps {
	backend: BackendClient;
}

const RegulationArticleSchema = Type.Object({
	id: Type.String(),
	act: Type.String(),
	article: Type.String(),
	heading: Type.String(),
	url: Type.String(),
	version: Type.String(),
	text: Type.String(),
});

const SearchEuLawOutputSchema = Type.Object({
	query: Type.String(),
	retriever: Type.String(),
	answerable_score: Type.Union([Type.Number(), Type.Null()]),
	answerable_threshold: Type.Union([Type.Number(), Type.Null()]),
	answerable: Type.Union([Type.Boolean(), Type.Null()]),
	articles: Type.Array(RegulationArticleSchema),
});

export function regulationTools(deps: RegulationToolDeps): EzcTool[] {
	const searchEuLaw = defineTool({
		name: "search_eu_law",
		description:
			"Search EU electricity-market law (94 articles of 6 acts: Regulation (EU) 2019/943, Directive (EU) 2019/944, and the guidelines 2015/1222 CACM, 2016/1719 forward capacity allocation, 2017/1485 system operation and 2017/2195 balancing; consolidated versions) and return the best-matching articles with id, act, article number, heading, url, corpus version and text, plus a coverage check (`answerable`). Other EU law (e.g. the Data Act or the AI Act) is not in this corpus. Retrieval only: write the answer yourself from these articles. Cite every claim by article id and url, and quote the corpus version when it matters. If the coverage check is false, the bundled corpus likely does not cover the question: tell the user so and do not keep searching (at most one rephrased search). If no returned article supports an answer, say so plainly; do not answer EU-law questions from memory.",
		parameters: Type.Object({
			query: Type.String({ minLength: 1, maxLength: 2000, description: "The legal question or key terms, in English" }),
			max_tokens: Type.Optional(
				Type.Integer({ minimum: 1000, maximum: 32000, description: "Token budget for the returned article text (default: backend's)" }),
			),
		}),
		outputSchema: SearchEuLawOutputSchema,
		level: "read",
		replay: "safe",
		run: async (params, signal) => {
			try {
				const result = await deps.backend.searchRegulation({ query: params.query, max_tokens: params.max_tokens }, signal);
				const articles = result.articles.map(({ id, act, article, heading, url, version, text }) => ({ id, act, article, heading, url, version, text }));
				return {
					outcome: "ok",
					data: {
						query: result.query,
						retriever: result.retriever,
						answerable_score: result.answerable_score,
						answerable_threshold: result.answerable_threshold,
						answerable: result.answerable,
						articles,
					},
					hint:
						articles.length === 0
							? "No article found: tell the user the corpus has no supporting article."
							: result.answerable === false
								? "Coverage check negative: the bundled EU corpus likely does not answer this question. Tell the user it does not cover it; do not keep searching (at most one rephrased search)."
								: "Cite article ids and urls. If none of these articles supports an answer, say so instead of guessing.",
				};
			} catch (error) {
				return backendFailure(error);
			}
		},
	});
	return [searchEuLaw];
}
