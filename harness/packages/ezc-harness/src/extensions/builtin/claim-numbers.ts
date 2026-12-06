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

// Grouped forms first (consistent thousand separator per number: US `1,234.5`, EU `1.234,5`, Swiss `1'234.5`, NBSP `1\u202f234,5`),
// then plain decimals. `(?<!\w)` skips `v2`, `M1`, `a3f9`. Supports ASCII `-`/`+` and Unicode minus `−` in exponents.
const NUMBER =
	/(?<!\w)(\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?!\d)(?:,\d+)?|\d{1,3}(?:['’]\d{3})+(?!\d)(?:[.,]\d+)?|\d{1,3}(?:[\u00a0\u202f]\d{3})+(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?:[eE]([-+\u2212]?\d+))?([ \t\u00a0\u202f]?%)?/g;
const LIST_MARKER = /^[ \t]*(?:[-*+][ \t]+)?\d+[.)][ \t]+/gm;

function parseNumber(digits: string, exponent: number): number {
	return exponent === 0 ? Number(digits) : Number(`${digits}e${exponent}`);
}

function candidatesOf(mantissa: string, exponent: number): NumberCandidate[] {
	const finish = (digits: string, decimals: number): NumberCandidate => ({
		value: parseNumber(digits, exponent),
		decimals: Math.max(0, decimals - exponent),
	});
	const other = /['’\u00a0\u202f]/.test(mantissa);
	const plain = mantissa.replace(/['’\u00a0\u202f]/g, "");
	const hasDot = plain.includes(".");
	const hasComma = plain.includes(",");
	if (!hasDot && !hasComma) return [finish(plain, 0)];
	if (hasDot && hasComma) {
		const lastDot = plain.lastIndexOf(".");
		const lastComma = plain.lastIndexOf(",");
		const decimalIndex = lastDot > lastComma ? lastDot : lastComma;
		const whole = plain.slice(0, decimalIndex).replace(/[.,]/g, "");
		const fraction = plain.slice(decimalIndex + 1);
		return [finish(`${whole}.${fraction}`, fraction.length)];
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
	if (typeof text !== "string" || text.length === 0) return [];
	const tokens: NumberToken[] = [];
	for (const match of text.replace(LIST_MARKER, " ").matchAll(NUMBER)) {
		const rawExponent = match[2];
		const exponent = rawExponent === undefined ? 0 : Number(rawExponent.replace("\u2212", "-"));
		tokens.push({ text: match[0].trim(), percent: match[3] !== undefined, candidates: candidatesOf(match[1]!, exponent) });
	}
	return tokens;
}

/** Plain integers in prose ("2 models", list numbers) that are not worth checking. */
export function isTrivial(token: NumberToken, ignoreUpTo: number): boolean {
	if (typeof ignoreUpTo !== "number" || !Number.isFinite(ignoreUpTo) || ignoreUpTo < 0) return false;
	return (
		!token.percent &&
		token.candidates.length > 0 &&
		token.candidates.every(c => Number.isFinite(c.value) && c.decimals === 0 && Math.abs(c.value) <= ignoreUpTo)
	);
}

function collectValuesInternal(value: unknown, into: number[], seen: Set<object>): void {
	if (typeof value === "number") {
		if (Number.isFinite(value)) into.push(Math.abs(value));
	} else if (typeof value === "bigint") {
		const num = Math.abs(Number(value));
		if (Number.isFinite(num)) into.push(num);
	} else if (typeof value === "string") {
		for (const token of extractNumbers(value)) {
			for (const c of token.candidates) {
				if (Number.isFinite(c.value)) into.push(Math.abs(c.value));
			}
		}
	} else if (value !== null && typeof value === "object") {
		if (seen.has(value)) return;
		seen.add(value);
		if (Array.isArray(value)) {
			for (const item of value) collectValuesInternal(item, into, seen);
		} else {
			for (const key of Object.keys(value)) {
				let item: unknown;
				try {
					item = (value as Record<string, unknown>)[key];
				} catch {
					continue;
				}
				collectValuesInternal(item, into, seen);
			}
		}
	}
}

/** Magnitudes of every number in a tool result: JSON numbers, and numbers inside its strings. */
export function collectValues(value: unknown, into: number[] = []): number[] {
	collectValuesInternal(value, into, new Set<object>());
	return into;
}

function within(shown: number, actual: number, decimals: number): boolean {
	if (!Number.isFinite(shown) || !Number.isFinite(actual)) return false;
	const safeDecimals = Number.isFinite(decimals) ? Math.max(0, decimals) : 0;
	const halfUnit = 0.5 * 10 ** -safeDecimals;
	const tolerance = halfUnit + 1e-11 * Math.max(halfUnit, Math.abs(shown), Math.abs(actual));
	return Math.abs(shown - actual) <= tolerance;
}

/** Does any known value support this written number (rules 1 to 4 in the file header)? */
export function isSupported(token: NumberToken, known: readonly number[]): boolean {
	if (!Array.isArray(known) || known.length === 0) return false;
	return token.candidates.some(candidate => {
		if (!Number.isFinite(candidate.value)) return false;
		const shown = Math.abs(candidate.value);
		return known.some(actual => {
			if (!Number.isFinite(actual)) return false;
			const magnitude = Math.abs(actual);
			return within(shown, magnitude, candidate.decimals) || (token.percent && within(shown / 100, magnitude, candidate.decimals + 2));
		});
	});
}
