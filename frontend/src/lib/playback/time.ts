// A playback position as h:mm:ss, or m:ss below an hour.
export function formatTimecode(seconds: number | null | undefined): string {
	const whole = Math.max(
		Math.floor(Number.isFinite(seconds) ? seconds! : 0),
		0,
	);
	const hours = Math.floor(whole / 3600);
	const minutes = Math.floor((whole % 3600) / 60);
	const secs = String(whole % 60).padStart(2, "0");
	if (hours > 0)
		return `${hours}:${String(minutes).padStart(2, "0")}:${secs}`;
	return `${minutes}:${secs}`;
}

export function clamp(value: number, min: number, max: number): number {
	return Math.min(Math.max(value, min), max);
}
