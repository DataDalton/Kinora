import { formatDistanceToNow } from "date-fns";
import { SHARE_LIMIT_NONE, SHARE_LIMIT_USE_GLOBAL } from "@/types/downloads";

// Display formatters for sizes, speeds, durations and times, shared by every page.

const BYTE_UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];
const KIB = 1024;

// The backend stores UTC without an offset, so a timestamp with no zone is read as UTC.
export function parseUtc(value: string): Date {
	const hasZone = /([zZ]|[+-]\d\d:?\d\d)$/.test(value);
	return new Date(hasZone ? value : `${value}Z`);
}

// A byte count in the largest binary unit that keeps it at one or more, with up to two
// decimals. A missing or negative count shows missing.
export function formatBytes(
	bytes: number | null | undefined,
	missing = "0 B",
): string {
	if (bytes === null || bytes === undefined || !Number.isFinite(bytes))
		return missing;
	if (bytes < 0) return missing;
	if (bytes === 0) return "0 B";
	const unit = Math.min(
		Math.max(Math.floor(Math.log(bytes) / Math.log(KIB)), 0),
		BYTE_UNITS.length - 1,
	);
	const value = Math.round((bytes / Math.pow(KIB, unit)) * 100) / 100;
	return `${value} ${BYTE_UNITS[unit]}`;
}

// A size given in kilobytes, in the same units as formatBytes.
export function formatKilobytes(
	kilobytes: number | null | undefined,
	missing = "0 B",
): string {
	if (kilobytes === null || kilobytes === undefined) return missing;
	return formatBytes(kilobytes * KIB, missing);
}

// A size given in megabytes, in the same units as formatBytes.
export function formatMegabytes(
	megabytes: number | null | undefined,
	missing = "0 B",
): string {
	if (megabytes === null || megabytes === undefined) return missing;
	return formatBytes(megabytes * KIB * KIB, missing);
}

// A speed in bytes per second. Zero is 0 B/s, and a speed nobody measured shows missing.
export function formatSpeed(
	bytesPerSecond: number | null | undefined,
	missing = "unknown",
): string {
	if (
		bytesPerSecond === null ||
		bytesPerSecond === undefined ||
		!Number.isFinite(bytesPerSecond) ||
		bytesPerSecond < 0
	)
		return missing;
	return `${formatBytes(bytesPerSecond)}/s`;
}

// Steps tried for a speed axis, scaled by powers of ten within the chosen unit.
const AXIS_STEPS = [1, 2, 2.5, 5];
// Intervals the axis is split into, so it shows this many steps above zero.
const AXIS_INTERVALS = 4;

export interface SpeedAxis {
	// Tick positions in bytes per second, from zero to the top of the axis.
	ticks: number[];
	// One unit for every tick, so labels read 250 KB/s, 500 KB/s, 750 KB/s.
	label: (bytesPerSecond: number) => string;
}

// Ticks for a speed chart whose highest value is maxBytesPerSecond. Each tick is a round
// number in the unit it is shown in, and every label uses the same unit.
export function speedAxis(maxBytesPerSecond: number): SpeedAxis {
	const max =
		Number.isFinite(maxBytesPerSecond) && maxBytesPerSecond > 0
			? maxBytesPerSecond
			: 0;
	let unit =
		max >= KIB
			? Math.min(
					Math.floor(Math.log(max) / Math.log(KIB)),
					BYTE_UNITS.length - 1,
				)
			: 0;
	const stepFor = (scaled: number) => {
		const rough = Math.max(scaled / AXIS_INTERVALS, unit === 0 ? 1 : 0);
		const power = Math.pow(10, Math.floor(Math.log10(rough || 1)));
		const multiple = AXIS_STEPS.find((step) => step * power >= rough) ?? 10;
		return multiple * power;
	};
	let step = stepFor(max / Math.pow(KIB, unit));
	// A top that reaches the next unit reads better in that unit, as 1 MB/s.
	if (step * AXIS_INTERVALS >= KIB && unit < BYTE_UNITS.length - 1) {
		unit += 1;
		step = stepFor(max / Math.pow(KIB, unit));
	}
	const scale = Math.pow(KIB, unit);
	const intervals = Math.max(
		Math.ceil(max / scale / step - 1e-9),
		AXIS_INTERVALS,
	);
	const ticks = Array.from(
		{ length: intervals + 1 },
		(_, i) => i * step * scale,
	);
	const decimals = step < 1 ? String(step).split(".")[1].length : 0;
	return {
		ticks,
		label: (bytesPerSecond) =>
			bytesPerSecond === 0
				? "0 B/s"
				: `${Number((bytesPerSecond / scale).toFixed(decimals))} ${BYTE_UNITS[unit]}/s`,
	};
}

// A rate limit in kilobytes per second, or Unlimited for null.
export function formatRateKib(kib: number | null): string {
	if (kib === null) return "Unlimited";
	return formatSpeed(kib * KIB);
}

// A duration in seconds as its two largest units, such as 2d 3h, 1h 5m, 4m 10s or 9s.
export function formatDuration(seconds: number): string {
	const whole = Math.max(Math.floor(seconds), 0);
	const days = Math.floor(whole / 86400);
	const hours = Math.floor((whole % 86400) / 3600);
	const minutes = Math.floor((whole % 3600) / 60);
	const secs = whole % 60;
	if (days > 0) return `${days}d ${hours}h`;
	if (hours > 0) return `${hours}h ${minutes}m`;
	if (minutes > 0) return `${minutes}m ${secs}s`;
	return `${secs}s`;
}

// A duration in milliseconds, in milliseconds below one second and as formatDuration above.
export function formatMilliseconds(
	ms: number | null | undefined,
	missing = "-",
): string {
	if (ms === null || ms === undefined) return missing;
	if (ms < 1000) return `${Math.round(ms)}ms`;
	return formatDuration(ms / 1000);
}

// Time left in seconds. A missing or negative estimate means the download is not moving.
export function formatEta(seconds: number | null | undefined): string {
	if (seconds === null || seconds === undefined || seconds < 0) return "∞";
	return formatDuration(seconds);
}

// A duration given in minutes into a compact label. A negative value is unlimited.
export function formatMinutes(minutes: number | null | undefined): string {
	if (minutes === null || minutes === undefined) return "None";
	if (minutes < 0) return "∞";
	return formatEta(minutes * 60);
}

// A running time in minutes as hours and minutes, such as 2h 5m or 45m.
export function formatRuntime(
	minutes: number | null | undefined,
	missing = "Unknown",
): string {
	if (!minutes || minutes < 0) return missing;
	const hours = Math.floor(minutes / 60);
	const mins = Math.floor(minutes % 60);
	return hours > 0 ? `${hours}h ${mins}m` : `${mins}m`;
}

// A track length or playback position in seconds as m:ss. With missing set, a zero or
// absent length shows missing, for lengths the metadata did not give.
export function formatClock(
	seconds: number | null | undefined,
	missing?: string,
): string {
	if (missing !== undefined && !seconds) return missing;
	const whole = Math.max(Math.floor(seconds ?? 0), 0);
	const mins = Math.floor(whole / 60);
	const secs = whole % 60;
	return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function formatRatio(ratio: number | null | undefined): string {
	if (ratio === null || ratio === undefined || ratio < 0) return "0.00";
	return ratio.toFixed(2);
}

// A qBittorrent share limit. -1 inherits the global limit, -2 or below is unlimited.
export function describeShareLimit(
	value: number,
	unit: "ratio" | "minutes",
	globalValue?: number | null,
): string {
	if (value === SHARE_LIMIT_USE_GLOBAL) {
		const inForce =
			globalValue == null
				? "Unlimited"
				: describeShareLimit(globalValue, unit);
		return `${inForce} (global)`;
	}
	if (value === SHARE_LIMIT_NONE) return "Unlimited";
	if (unit === "ratio") return value.toFixed(2);
	return formatMinutes(value);
}

// A Unix time in seconds as a local date and time.
export function formatTimestamp(epoch: number | null | undefined): string {
	if (!epoch || epoch <= 0) return "N/A";
	return new Date(epoch * 1000).toLocaleString();
}

// How long ago or how far ahead a timestamp is, such as "5 minutes ago" or "in 2 hours".
// A timestamp with no zone is read as UTC.
export function relativeTime(
	value: string | null | undefined,
	missing = "never",
): string {
	if (!value) return missing;
	const date = parseUtc(value);
	if (Number.isNaN(date.getTime())) return "unknown";
	return formatDistanceToNow(date, { addSuffix: true });
}

// A size limit in megabytes for a text field, in MB below one gigabyte and GB from there.
// parseSizeInput reads the same text back.
export function formatSizeInput(megabytes: number | null | undefined): string {
	if (!megabytes) return "0 MB";
	if (megabytes >= KIB) return `${+(megabytes / KIB).toFixed(1)} GB`;
	return `${megabytes} MB`;
}

// Megabytes from a size typed as a number with an optional MB or GB unit, or 0 when the text
// is not a size. A bare number is megabytes.
export function parseSizeInput(value: string): number {
	const match = value.trim().match(/^(\d+(?:\.\d+)?)\s*(GB|MB)?$/i);
	if (!match) return 0;
	const amount = parseFloat(match[1]);
	if (match[2]?.toUpperCase() === "GB") return Math.round(amount * KIB);
	return Math.round(amount);
}

// A count with its noun in the matching form, such as "1 permission" or "3 permissions".
// The plural defaults to the singular with an s added.
export function countLabel(
	count: number,
	singular: string,
	plural = `${singular}s`,
): string {
	return `${count} ${count === 1 ? singular : plural}`;
}
