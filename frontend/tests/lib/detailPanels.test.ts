import { describe, expect, test } from "vitest";
import { groupColumnCount, shortestColumnPlacement } from "@/lib/detailPanels";

const MIN_WIDTH = 480;
const GAP = 24;

describe("detail panel placement", () => {
	test("a group never gets more columns than it has panels", () => {
		// Wide enough for three columns.
		const width = MIN_WIDTH * 3 + GAP * 2 + 100;
		expect(groupColumnCount(2, width, MIN_WIDTH, GAP)).toBe(2);
		expect(groupColumnCount(1, width, MIN_WIDTH, GAP)).toBe(1);
		expect(groupColumnCount(5, width, MIN_WIDTH, GAP)).toBe(3);
	});

	test("a narrow container gets one column", () => {
		expect(groupColumnCount(4, MIN_WIDTH - 1, MIN_WIDTH, GAP)).toBe(1);
		expect(groupColumnCount(4, 0, MIN_WIDTH, GAP)).toBe(1);
	});

	test("every column gets a panel before any column takes a second", () => {
		// A short, a medium and a tall panel, which a top to bottom column flow puts in two
		// of three columns.
		const placement = shortestColumnPlacement([100, 200, 600], 3, GAP);
		expect(placement.columns).toEqual([0, 1, 2]);
		expect(placement.height).toBe(600);
	});

	test("later panels go under the shortest column", () => {
		const placement = shortestColumnPlacement([600, 100, 200, 150], 3, GAP);
		expect(placement.columns).toEqual([0, 1, 2, 1]);
		expect(placement.tops[3]).toBe(100 + GAP);
		expect(placement.height).toBe(600);
	});

	test("an empty group takes no height", () => {
		expect(shortestColumnPlacement([], 3, GAP).height).toBe(0);
	});
});
