// Turns a failed API call into text that is safe to render. FastAPI sends detail as a
// string for raised HTTP errors, as {code, message} for coded refusals, and as a list of
// field errors for request validation failures. Anything else falls back to the given text.
export function apiErrorMessage(error: unknown, fallback: string): string {
	const detail = (error as { response?: { data?: { detail?: unknown } } })
		?.response?.data?.detail;
	if (typeof detail === "string" && detail.trim()) return detail;
	if (Array.isArray(detail)) {
		const messages = detail
			.map((entry) =>
				typeof entry === "string"
					? entry
					: typeof entry?.msg === "string"
						? entry.msg
						: null,
			)
			.filter((message): message is string => Boolean(message));
		if (messages.length) return messages.join(". ");
	}
	const message = (detail as { message?: unknown } | null | undefined)
		?.message;
	if (typeof message === "string" && message.trim()) return message;
	return fallback;
}
