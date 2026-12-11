// Subtitle delay limits and steps in milliseconds. Positive delays show text later.
export const OFFSET_LIMIT_MS = 10_000;
export const OFFSET_STEP_MS = 50;
// Change made by the [ and ] keys.
export const OFFSET_NUDGE_MS = 50;
// Wait after the last change before the delay is saved to the server.
export const OFFSET_SAVE_DELAY_MS = 600;

// Rounds to the step and keeps the value inside the limits.
export function clampOffset(offsetMs: number): number {
	if (!Number.isFinite(offsetMs)) return 0;
	const stepped = Math.round(offsetMs / OFFSET_STEP_MS) * OFFSET_STEP_MS;
	const limited = Math.min(
		OFFSET_LIMIT_MS,
		Math.max(-OFFSET_LIMIT_MS, stepped),
	);
	// Math.round can give -0, which would print as "-0.00 s".
	return limited === 0 ? 0 : limited;
}

// A delay as seconds with a sign, such as "+0.25 s" or "-1.50 s".
export function formatOffset(offsetMs: number): string {
	if (offsetMs === 0) return "0.00 s";
	const sign = offsetMs > 0 ? "+" : "-";
	return `${sign}${(Math.abs(offsetMs) / 1000).toFixed(2)} s`;
}
