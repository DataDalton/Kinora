import { describe, expect, test } from "vitest";
import {
	LOAD_WINDOW_SECONDS,
	mergeLoadPoints,
	type LoadPoint,
	type PlaybackHistoryEntry,
} from "@/lib/playbackActivity";
import { chartRows, niceTicks } from "@/components/activity/LoadChart";
import {
	buildEvents,
	dayLabel,
	matchesFilters,
} from "@/components/activity/ActivityHistory";
import type { DownloadRow } from "@/components/activity/types";

function point(at: number, cpu = 10): LoadPoint {
	return {
		at,
		cpu,
		memory: null,
		gpu: null,
		encoder: null,
		decoder: null,
		networkBytesPerSecond: null,
		conversions: null,
	};
}

const GROUPS = {
	active: ["downloading"],
	completed: ["completed"],
	failed: ["failed", "import_failed"],
};

function download(
	id: number,
	status: string,
	startedAt: string,
	completedAt: string | null = null,
): DownloadRow {
	return {
		id,
		media_id: 1,
		media_type: "movie",
		item_url: null,
		torrent_hash: String(id),
		torrent_title: `Release-${id}`,
		indexer: "x",
		quality: "1080p",
		size: 1,
		status,
		progress: 1,
		download_client: "qbittorrent",
		started_at: startedAt,
		completed_at: completedAt,
		error_message: null,
	};
}

function played(id: number, username: string, startedAt: string) {
	return {
		id,
		username,
		startedAt,
		endedAt: null,
	} as unknown as PlaybackHistoryEntry;
}

describe("load history", () => {
	test("stored and live points join in order, one per time, inside the window", () => {
		const end = 10_000;
		const merged = mergeLoadPoints(
			[point(end - LOAD_WINDOW_SECONDS - 3), point(end - 6, 1)],
			[point(end - 6, 2), point(end)],
		);
		expect(merged.map((item) => item.at)).toEqual([end - 6, end]);
		// A live point replaces a stored one of the same time.
		expect(merged[0].cpu).toBe(2);
	});

	test("value ticks are round in the unit the labels show", () => {
		expect(niceTicks(18)).toEqual([0, 10, 20]);
		// Bytes per second shown as bits, so the ticks land on round bit rates.
		expect(niceTicks(1_900_000, 8).map((value) => value * 8)).toEqual([
			0, 10_000_000, 20_000_000,
		]);
		expect(niceTicks(0)).toEqual([0, 1]);
	});

	test("a long pause between samples breaks the chart line", () => {
		const rows = chartRows([point(0), point(3), point(60)]);
		expect(rows).toHaveLength(4);
		expect(rows[2]).toEqual({ at: 31.5 });
	});
});

describe("activity history", () => {
	const events = buildEvents(
		[
			download(
				1,
				"completed",
				"2026-12-01T08:00:00Z",
				"2026-12-01T09:00:00Z",
			),
			download(2, "failed", "2026-11-28T08:00:00Z"),
			download(3, "downloading", "2026-12-01T10:00:00Z"),
		],
		[played(9, "Mia", "2026-12-01T12:00:00Z")],
		GROUPS,
	);

	test("settled downloads and play sessions sort newest first", () => {
		expect(events.map((event) => event.kind)).toEqual([
			"playback",
			"completed",
			"failed",
		]);
		expect(events[1].at).toBe(Date.parse("2026-12-01T09:00:00Z"));
	});

	test("filters by kind, person and time", () => {
		const kinds = (
			type: Parameters<typeof matchesFilters>[1],
			person = "all",
			since: number | null = null,
		) =>
			events
				.filter((event) => matchesFilters(event, type, person, since))
				.map((event) => event.kind);
		expect(kinds("downloads")).toEqual(["completed", "failed"]);
		expect(kinds("failed")).toEqual(["failed"]);
		expect(kinds("playback")).toEqual(["playback"]);
		expect(kinds("all", "Mia")).toEqual(["playback"]);
		expect(kinds("all", "Someone-Else")).toEqual([]);
		expect(kinds("all", "all", Date.parse("2026-11-30T00:00:00Z"))).toEqual(
			["playback", "completed"],
		);
	});

	test("days read as Today, Yesterday or a date", () => {
		const now = new Date(2026, 11, 2, 15).getTime();
		expect(dayLabel(new Date(2026, 11, 2).getTime(), now)).toBe("Today");
		expect(dayLabel(new Date(2026, 11, 1).getTime(), now)).toBe(
			"Yesterday",
		);
		expect(dayLabel(new Date(2026, 10, 20).getTime(), now)).toContain("20");
	});
});
