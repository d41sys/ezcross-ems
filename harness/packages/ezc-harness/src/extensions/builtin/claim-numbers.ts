/**
 * Number extraction and matching for the claim-check extension (H1).
 *
 * EMS-specific (no omp counterpart): the matching rules for the claim-check
 * extension, written for @ezcross/ezc-harness.
 *
 * Normalisation, applied to numbers in the answer (tool results carry
 * canonical JSON numbers, so they only need parsing):
 *  1. Thousand separators `,` `.` `'` `’` NBSP NNBSP are removed when the groups
 *     are well formed (`1,234,567`, `1.234.567`, `12 345` with NBSP). With both
 *     `.` and `,` present the last one is the decimal mark (`12.345,67`).
 *     A lone `,`/`.` followed by exactly three digits (`1,234`, `3.142`) is
 *     ambiguous, so both readings are tried; any reading that matches counts.
 *     Plain ASCII spaces are not separators (`7 150` stays two numbers).
 *  2. Sign is ignored: "490 kWh lower" supports a tool value of -490.
 *  3. Precision is what is written, trailing zeros included: a number written
 *     with d decimals matches a tool value within half a unit of the last
 *     written digit (4,180 supports 4179.65; `12.50` supports 12.5 and 12.54,
 *     not 12.6).
 *  4. `x%` also matches a tool fraction x/100 (0.1234 supports 12.3%), at the
 *     precision of the displayed percent, besides a tool value already in percent.
 *  5. Plain integers up to `ignoreSmallIntegers` (default 10) are ignored:
 *     list numbers, counts in prose. Markdown list markers (`1.`) are stripped.
 * Not handled, flagged as unsupported: scale words ("6.1k", "2 million"),
 * spelled-out numbers, and numbers the model computed itself.
 */

export interface NumberCandidate {
	value: number;
	/** Digits after the decimal mark as written. */
	decimals: number;
}

export interface NumberToken {
	/** The text as written, e.g. `4,180` or `12.5%`. */
	text: string;
	percent: boolean;
	/** One entry, or two when a lone separator is ambiguous. */
	candidates: NumberCandidate[];
}

// Grouped form first (1,234 / 1.234.567 / 12.345,67), then plain decimals. `(?<!\w)` skips `v2`, `M1`, `a3f9`.
const NUMBER = /(?<!\w)(\d{1,3}(?:[,.'’\u00a0\u202f]\d{3})+(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?:[eE]([-+]?\d+))?(\s?%)?/g;
const LIST_MARKER = /^[ \t]*(?:[-*+][ \t]+)?\d+[.)][ \t]+/gm;

function candidatesOf(mantissa: string, exponent: number): NumberCandidate[] {
	const finish = (digits: string, decimals: number): NumberCandidate => ({
		value: Number(digits) * 10 ** exponent,
		decimals: Math.max(0, decimals - exponent),
	});
	const other = /['’\u00a0\u202f]/.test(mantissa);
	const plain = mantissa.replace(/['’\u00a0\u202f]/g, "");
	const hasDot = plain.includes(".");
	const hasComma = plain.includes(",");
	if (!hasDot && !hasComma) return [finish(plain, 0)];
	if (hasDot && hasComma) {
		const decimalMark = plain.lastIndexOf(".") > plain.lastIndexOf(",") ? "." : ",";
		const thousandMark = decimalMark === "." ? "," : ".";
		const [whole = "", fraction = ""] = plain.split(decimalMark);
		return [finish(`${whole.split(thousandMark).join("")}.${fraction}`, fraction.length)];
	}
	const mark = hasDot ? "." : ",";
	const parts = plain.split(mark);
	if (parts.length > 2) return [finish(parts.join(""), 0)];
	const [whole = "", fraction = ""] = parts;
	const asDecimal = finish(`${whole}.${fraction}`, fraction.length);
	const groupedLike = fraction.length === 3 && whole.length >= 1 && whole.length <= 3 && !whole.startsWith("0");
	if (other || !groupedLike) return [asDecimal];
	return [finish(`${whole}${fraction}`, 0), asDecimal];
}

/** Numbers in prose, in order of appearance. */
export function extractNumbers(text: string): NumberToken[] {
	const tokens: NumberToken[] = [];
	for (const match of text.replace(LIST_MARKER, " ").matchAll(NUMBER)) {
		const exponent = match[2] === undefined ? 0 : Number(match[2]);
		tokens.push({ text: match[0].trim(), percent: match[3] !== undefined, candidates: candidatesOf(match[1]!, exponent) });
	}
	return tokens;
}

/** Plain integers in prose ("2 models", list numbers) that are not worth checking. */
export function isTrivial(token: NumberToken, ignoreUpTo: number): boolean {
	return !token.percent && token.candidates.every(c => c.decimals === 0 && Math.abs(c.value) <= ignoreUpTo);
}

/** Magnitudes of every number in a tool result: JSON numbers, and numbers inside its strings. */
export function collectValues(value: unknown, into: number[] = []): number[] {
	if (typeof value === "number") {
		if (Number.isFinite(value)) into.push(Math.abs(value));
	} else if (typeof value === "string") {
		for (const token of extractNumbers(value)) for (const c of token.candidates) into.push(Math.abs(c.value));
	} else if (Array.isArray(value)) {
		for (const item of value) collectValues(item, into);
	} else if (value !== null && typeof value === "object") {
		for (const item of Object.values(value)) collectValues(item, into);
	}
	return into;
}

function within(shown: number, actual: number, decimals: number): boolean {
	const halfUnit = 0.5 * 10 ** -decimals;
	return Math.abs(shown - actual) <= halfUnit + 1e-9 * Math.max(1, Math.abs(actual));
}

/** Does any known value support this written number (rules 1 to 4 in the file header)? */
export function isSupported(token: NumberToken, known: readonly number[]): boolean {
	return token.candidates.some(candidate => {
		const shown = Math.abs(candidate.value);
		return known.some(
			actual => within(shown, actual, candidate.decimals) || (token.percent && within(shown / 100, actual, candidate.decimals + 2)),
		);
	});
}
