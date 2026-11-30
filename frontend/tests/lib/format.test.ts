import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
	countLabel,
	formatBytes,
	formatClock,
	formatDuration,
	formatKilobytes,
	formatMilliseconds,
	formatRateKib,
	formatRuntime,
	formatSizeInput,
	formatSpeed,
	parseSizeInput,
	parseUtc,
	relativeTime,
	speedAxis,
	describeShareLimit,
} from "@/lib/format";

describe("formatBytes", () => {
	test("reaches terabytes and petabytes", () => {
		expect(formatBytes(1024 ** 4)).toBe("1 TB");
		expect(formatBytes(1.5 * 1024 ** 5)).toBe("1.5 PB");
	});

	test("keeps up to two decimals", () => {
		expect(formatBytes(1536)).toBe("1.5 KB");
		expect(formatBytes(1024 ** 3 * 1.234)).toBe("1.23 GB");
		expect(formatBytes(500)).toBe("500 B");
	});

	test("shows zero as 0 B and a missing size as the placeholder", () => {
		expect(formatBytes(0, "Unknown")).toBe("0 B");
		expect(formatBytes(null, "Unknown")).toBe("Unknown");
		expect(formatBytes(undefined)).toBe("0 B");
		expect(formatBytes(-5, "")).toBe("");
	});

	test("kilobytes use the same units", () => {
		expect(formatKilobytes(512)).toBe("512 KB");
		expect(formatKilobytes(1024 * 1024)).toBe("1 GB");
	});
});

describe("formatSpeed", () => {
	test("zero reads 0 B/s and a missing speed reads unknown", () => {
		expect(formatSpeed(0)).toBe("0 B/s");
		expect(formatSpeed(null)).toBe("unknown");
		expect(formatSpeed(2.5 * 1024 * 1024)).toBe("2.5 MB/s");
	});

	test("rate limits in kilobytes", () => {
		expect(formatRateKib(null)).toBe("Unlimited");
		expect(formatRateKib(512)).toBe("512 KB/s");
		expect(formatRateKib(1536)).toBe("1.5 MB/s");
	});
});

describe("durations", () => {
	test("two largest units", () => {
		expect(formatDuration(9)).toBe("9s");
		expect(formatDuration(250)).toBe("4m 10s");
		expect(formatDuration(3900)).toBe("1h 5m");
		expect(formatDuration(2 * 86400 + 3 * 3600)).toBe("2d 3h");
	});

	test("milliseconds", () => {
		expect(formatMilliseconds(null)).toBe("-");
		expect(formatMilliseconds(250)).toBe("250ms");
		expect(formatMilliseconds(65000)).toBe("1m 5s");
	});

	test("runtime in minutes", () => {
		expect(formatRuntime(125)).toBe("2h 5m");
		expect(formatRuntime(45)).toBe("45m");
		expect(formatRuntime(null)).toBe("Unknown");
		expect(formatRuntime(0, "")).toBe("");
	});

	test("m:ss clock", () => {
		expect(formatClock(65)).toBe("1:05");
		expect(formatClock(65.7)).toBe("1:05");
		expect(formatClock(0)).toBe("0:00");
		expect(formatClock(0, "--:--")).toBe("--:--");
		expect(formatClock(null, "")).toBe("");
	});
});

describe("size input", () => {
	test("round trips through the text field", () => {
		expect(formatSizeInput(0)).toBe("0 MB");
		expect(formatSizeInput(700)).toBe("700 MB");
		expect(formatSizeInput(1536)).toBe("1.5 GB");
		expect(parseSizeInput(formatSizeInput(1536))).toBe(1536);
		expect(parseSizeInput("2 gb")).toBe(2048);
		expect(parseSizeInput("abc")).toBe(0);
	});
});

describe("relative time", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date("2026-01-01T12:00:00Z"));
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	test("reads a timestamp with no zone as UTC", () => {
		expect(parseUtc("2026-01-01T10:00:00").toISOString()).toBe(
			"2026-01-01T10:00:00.000Z",
		);
		expect(relativeTime("2026-01-01T10:00:00")).toBe("about 2 hours ago");
		expect(relativeTime("2026-01-01T10:00:00+00:00")).toBe(
			"about 2 hours ago",
		);
	});

	test("missing and invalid values", () => {
		expect(relativeTime(null)).toBe("never");
		expect(relativeTime(null, "Never")).toBe("Never");
		expect(relativeTime("not a date")).toBe("unknown");
	});
});

describe("countLabel", () => {
	test("uses the singular for one and the plural otherwise", () => {
		expect(countLabel(1, "permission")).toBe("1 permission");
		expect(countLabel(0, "permission")).toBe("0 permissions");
		expect(countLabel(3, "permission")).toBe("3 permissions");
		expect(countLabel(2, "match", "matches")).toBe("2 matches");
	});
});

describe("speedAxis", () => {
	const labels = (max: number) => {
		const axis = speedAxis(max);
		return axis.ticks.map(axis.label);
	};

	test("ticks are round in the unit shown, with one unit for every label", () => {
		// The chart that read 976.56 KB/s at the top, from steps round in bytes.
		expect(labels(900 * 1024)).toEqual([
			"0 B/s",
			"250 KB/s",
			"500 KB/s",
			"750 KB/s",
			"1000 KB/s",
		]);
	});

	test("a top that reaches the next unit is shown in that unit", () => {
		expect(labels(1010 * 1024)).toEqual([
			"0 B/s",
			"0.25 MB/s",
			"0.5 MB/s",
			"0.75 MB/s",
			"1 MB/s",
		]);
	});

	test("the axis always reaches the highest value", () => {
		for (const max of [3, 700, 5000, 333 * 1024, 7.3 * 1024 * 1024]) {
			const ticks = speedAxis(max).ticks;
			expect(ticks[0]).toBe(0);
			expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(max);
		}
	});

	test("an idle chart still gets a readable axis", () => {
		expect(labels(0)).toEqual([
			"0 B/s",
			"1 B/s",
			"2 B/s",
			"3 B/s",
			"4 B/s",
		]);
	});
});

describe("describeShareLimit", () => {
	test("reads qBittorrent's share limit values", () => {
		expect(describeShareLimit(-2, "ratio")).toBe("Unlimited (global)");
		expect(describeShareLimit(-2, "ratio", 2)).toBe("2.00 (global)");
		expect(describeShareLimit(-1, "ratio")).toBe("Unlimited");
		expect(describeShareLimit(1.5, "ratio")).toBe("1.50");
	});
});
