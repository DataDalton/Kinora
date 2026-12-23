import { beforeEach, describe, expect, test } from "vitest";
import type { LocalDownload } from "@/lib/offline/db";
import {
	countOfflineSeconds,
	downloadsFor,
	offlineLimitReason,
	rememberedViewer,
	rememberViewer,
	viewerFrom,
} from "@/lib/offline/viewer";
import { normalizeProfile } from "@/lib/api/watch";

const NOON = new Date(2026, 5, 10, 12, 0);

function kid(overrides: Record<string, unknown> = {}) {
	return viewerFrom(
		normalizeProfile({ id: 3, name: "Kit", isKids: true, ...overrides }),
		NOON,
	);
}

function download(id: number, extra: Partial<LocalDownload>): LocalDownload {
	return { id, licence: null, ...extra } as LocalDownload;
}

beforeEach(() => localStorage.clear());

describe("downloads a profile sees", () => {
	const licence = `${btoa(JSON.stringify({ p: 3 })).replace(/=+$/, "")}.x`;
	const all = [
		download(1, { profileId: 3 }),
		download(2, { profileId: 1 }),
		download(3, { licence }),
		download(4, {}),
	];

	test("a kids profile gets its own, older records are read from the licence", () => {
		expect(downloadsFor(kid(), all).map((entry) => entry.id)).toEqual([
			1, 3,
		]);
	});

	test("other profiles get every download on the device", () => {
		expect(downloadsFor(kid({ isKids: false }), all)).toHaveLength(4);
		expect(downloadsFor(null, all)).toHaveLength(4);
	});
});

describe("limits without the server", () => {
	test("the viewer is kept in the browser", () => {
		rememberViewer(kid({ dailyMinutes: 30 }));
		expect(rememberedViewer()?.dailyMinutes).toBe(30);
	});

	test("bedtime past midnight", () => {
		const viewer = kid({ bedtimeStart: "20:30", bedtimeEnd: "07:00" });
		const at = (hour: number, minute: number) =>
			offlineLimitReason(viewer, new Date(2026, 5, 10, hour, minute));
		expect(at(20, 29)).toBeNull();
		expect(at(20, 30)).toContain("07:00");
		expect(at(6, 59)).not.toBeNull();
		expect(at(7, 0)).toBeNull();
	});

	test("time watched offline adds to what the server counted that day", () => {
		const viewer = kid({ dailyMinutes: 30, minutesWatchedToday: 25 });
		expect(offlineLimitReason(viewer, NOON)).toBeNull();
		countOfflineSeconds(3, 200, NOON);
		expect(offlineLimitReason(viewer, NOON)).toBeNull();
		countOfflineSeconds(3, 100, NOON);
		expect(offlineLimitReason(viewer, NOON)).toContain("watch time");
		expect(
			offlineLimitReason(viewer, new Date(2026, 5, 11, 12, 0)),
		).toBeNull();
	});
});
