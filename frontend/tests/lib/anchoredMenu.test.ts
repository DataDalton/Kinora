import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { anchoredMenuStyle } from "@/lib/anchoredMenu";

const MENU = { width: 288, maxHeight: 400, contentHeight: 210 };

function pageOf(width: number, height: number) {
	vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(
		width,
	);
	vi.stubGlobal("innerHeight", height);
}

beforeEach(() => pageOf(1000, 800));
afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

test("a menu lines up with the left edge of its button when it fits", () => {
	expect(anchoredMenuStyle(new DOMRect(100, 50, 120, 40), MENU)).toEqual({
		left: 100,
		width: 288,
		maxHeight: 400,
		top: 94,
	});
});

test("a button near the right side lines its menu up with its right edge", () => {
	const style = anchoredMenuStyle(new DOMRect(860, 50, 120, 40), MENU);
	expect(style.left).toBe(980 - 288);
});

test("a menu wider than the page shrinks to fit it", () => {
	pageOf(240, 800);
	const style = anchoredMenuStyle(new DOMRect(100, 50, 120, 40), MENU);
	expect(style).toMatchObject({ left: 8, width: 224 });
});

test("a menu that fits below its button opens downwards", () => {
	const style = anchoredMenuStyle(new DOMRect(100, 530, 120, 40), MENU);
	expect(style).toMatchObject({ top: 574, maxHeight: 218 });
});

test("a menu that does not fit below its button opens upwards", () => {
	const style = anchoredMenuStyle(new DOMRect(100, 700, 120, 40), MENU);
	expect(style).toMatchObject({ bottom: 104, maxHeight: 400 });
	expect(style.top).toBeUndefined();
});
