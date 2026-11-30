import { describe, expect, test } from "vitest";
import { previewCount } from "@/components/PreviewGrid";

describe("previewCount", () => {
	test("shows whole rows only", () => {
		expect(previewCount(20, 10, 2)).toBe(20);
		expect(previewCount(12, 10, 2)).toBe(10);
		expect(previewCount(20, 6, 2)).toBe(12);
		expect(previewCount(20, 7, 2)).toBe(14);
	});

	test("shows every item when they do not fill one row", () => {
		expect(previewCount(4, 10, 2)).toBe(4);
		expect(previewCount(0, 10, 2)).toBe(0);
	});

	test("shows a two-row preview at six columns before the grid is measured", () => {
		expect(previewCount(20, 0, 2)).toBe(12);
		expect(previewCount(5, 0, 2)).toBe(5);
	});
});
