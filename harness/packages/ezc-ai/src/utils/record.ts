/** Field access on data from outside: anything that is not an object reads as an empty one. */
export const record = (value: unknown): Record<string, unknown> =>
	value !== null && typeof value === "object" ? (value as Record<string, unknown>) : {};
