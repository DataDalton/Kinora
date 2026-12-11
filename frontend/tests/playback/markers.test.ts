import { beforeEach, describe, expect, test } from "vitest";
import {
	autoplayStreak,
	markerAt,
	setAutoplayStreak,
	thumbnailTileAt,
	upNextStart,
	UP_NEXT_LEAD_SECONDS,
	usableMarkers,
} from "@/lib/playback/markers";

const SHEETS = {
	interval: 10,
	columns: 5,
	rows: 4,
	tileWidth: 160,
	tileHeight: 90,
	sheets: ["/sheet0.webp?t=a", "/sheet1.webp?t=a"],
};

describe("markers", () => {
	test("drops broken and tiny markers and orders by start", () => {
		const markers = usableMarkers([
			{ kind: "credits", start: 1300, end: 1400 },
			{ kind: "intro", start: 30, end: 30.5 },
			{ kind: "recap", start: 0, end: Number.NaN },
			{ kind: "intro", start: 60, end: 120 },
		]);
		expect(markers.map((marker) => marker.start)).toEqual([60, 1300]);
		expect(usableMarkers(undefined)).toEqual([]);
	});

	test("finds the marker playing at a time, end excluded", () => {
		const markers = usableMarkers([{ kind: "intro", start: 60, end: 120 }]);
		expect(markerAt(markers, 59)).toBeNull();
		expect(markerAt(markers, 60)?.kind).toBe("intro");
		expect(markerAt(markers, 120)).toBeNull();
	});

	test("the card starts at late credits or near the end", () => {
		const credits = usableMarkers([
			{ kind: "credits", start: 10, end: 40 },
			{ kind: "credits", start: 1300, end: 1400 },
		]);
		expect(upNextStart(credits, 1400)).toBe(1300);
		expect(upNextStart([], 1400)).toBe(1400 - UP_NEXT_LEAD_SECONDS);
		expect(upNextStart([], 0)).toBeNull();
	});
});

describe("thumbnail tiles", () => {
	test("maps a time to its sheet and tile offset", () => {
		expect(thumbnailTileAt(SHEETS, 0)).toEqual({
			url: "/sheet0.webp?t=a",
			x: 0,
			y: 0,
			width: 160,
			height: 90,
		});
		// Tile 7 sits in column 2 of row 1.
		expect(thumbnailTileAt(SHEETS, 75)).toMatchObject({
			url: "/sheet0.webp?t=a",
			x: 320,
			y: 90,
		});
		// Tile 21 is the second tile of the second sheet.
		expect(thumbnailTileAt(SHEETS, 215)).toMatchObject({
			url: "/sheet1.webp?t=a",
			x: 160,
			y: 0,
		});
	});

	test("clamps past the last tile and refuses empty sheets", () => {
		expect(thumbnailTileAt(SHEETS, 99999)).toMatchObject({
			url: "/sheet1.webp?t=a",
			x: 640,
			y: 270,
		});
		expect(thumbnailTileAt({ ...SHEETS, sheets: [] }, 5)).toBeNull();
		expect(thumbnailTileAt({ ...SHEETS, interval: 0 }, 5)).toBeNull();
		expect(thumbnailTileAt(null, 5)).toBeNull();
	});
});

describe("autoplay streak", () => {
	beforeEach(() => sessionStorage.clear());

	test("counts in session storage and clears at zero", () => {
		expect(autoplayStreak()).toBe(0);
		setAutoplayStreak(3);
		expect(autoplayStreak()).toBe(3);
		setAutoplayStreak(0);
		expect(sessionStorage.getItem("kinora.autoplayStreak")).toBeNull();
	});
});
