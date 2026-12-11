import { readFileSync } from "node:fs";
import path from "node:path";
import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import PageHeader from "@/components/PageHeader";
import {
	DETAIL_LAYOUT_CLASS,
	DETAIL_PANELS_CLASS,
	cardGridStyle,
	fullRowStyle,
	pageWidthClass,
	posterGridStyle,
} from "@/lib/pageLayout";

// Admin pages, which use the whole width beside the sidebar.
const ADMIN_PAGES = [
	"media-profiles",
	"transcoding",
	"settings",
	"settings/indexers",
	"notifications",
	"profile",
];
// Detail pages, which hold the poster column beside a grid of panels.
const DETAIL_PAGES = [
	"movies/[id]",
	"shows/[id]",
	"anime/[id]",
	"music/album/[id]",
	"music/track/[id]",
];
const appRoot = path.resolve(__dirname, "../../src/app");
const globalsCss = readFileSync(path.join(appRoot, "globals.css"), "utf8");

function pageSource(page: string) {
	return readFileSync(path.join(appRoot, page, "page.tsx"), "utf8");
}

function headerInner(width?: "wide" | "narrow") {
	const { container } = render(
		<PageHeader title="Movies" description="Library" width={width} />,
	);
	return (container.firstElementChild as HTMLElement)
		.firstElementChild as HTMLElement;
}

describe("page layout", () => {
	test("wide pages fill the width and narrow pages keep the centered container", () => {
		expect(pageWidthClass("wide")).not.toContain("container");
		expect(pageWidthClass("narrow")).toContain("container mx-auto");
	});

	test("the header lines up with the body width it is given, narrow by default", () => {
		expect(headerInner().className).toContain("container mx-auto");
		expect(headerInner("wide").className).not.toContain("container");
		expect(headerInner("wide").className).toContain(pageWidthClass("wide"));
	});

	test("poster and card grids add columns as space grows", () => {
		expect(posterGridStyle.gridTemplateColumns).toContain("auto-fill");
		expect(cardGridStyle.gridTemplateColumns).toContain("auto-fill");
	});

	test.each([...ADMIN_PAGES, ...DETAIL_PAGES, "music/artist/[id]"])(
		"the %s page header and body are full width",
		(page) => {
			const source = pageSource(page);
			expect(source).not.toContain("container mx-auto");
			expect(source).not.toMatch(/max-w-\w+ mx-auto|mx-auto max-w-/);
			const header = source.match(/<PageHeader[\s\S]*?>/g) ?? [];
			for (const tag of header) {
				expect(tag).toContain('width="wide"');
			}
		},
	);

	test.each(DETAIL_PAGES)(
		"the %s page puts its poster column beside the flowing panels",
		(page) => {
			const source = pageSource(page);
			expect(source).toContain("className={DETAIL_LAYOUT_CLASS}");
			expect(source).toContain("className={DETAIL_PANELS_CLASS}");
			expect(source).toContain("ref={arrangeDetailPanels}");
			expect(source).not.toContain("lg:col-span");
		},
	);

	test("the detail layout stacks on narrow screens and adds the poster column from lg up", () => {
		expect(DETAIL_LAYOUT_CLASS).toBe("detail-layout");
		expect(globalsCss).toMatch(
			/\.detail-layout\s*\{[^}]*grid-template-columns:\s*minmax\(0, 1fr\)/,
		);
		expect(globalsCss).toMatch(
			/@media \(min-width: 64rem\)\s*\{\s*\.detail-layout\s*\{\s*grid-template-columns: \d+rem minmax\(0, 1fr\)/,
		);
	});

	test("detail panels flow into columns and full row panels span every column", () => {
		expect(DETAIL_PANELS_CLASS).toBe("detail-panels");
		expect(globalsCss).toMatch(/\.detail-panels\s*\{[^}]*column-width:/);
		expect(globalsCss).toMatch(
			/\.detail-panels > \*\s*\{[^}]*break-inside: avoid/,
		);
		expect(fullRowStyle.columnSpan).toBe("all");
		expect(fullRowStyle.display).toBe("block");
	});

	test("a detail header draws the backdrop behind the title", () => {
		const { container } = render(
			<PageHeader
				title="Movie"
				description="2026"
				width="wide"
				backdropUrl="https://image.tmdb.org/t/p/w1280/backdrop.jpg"
			/>,
		);
		const outer = container.firstElementChild as HTMLElement;
		expect(outer.style.backgroundImage).toContain("backdrop.jpg");
		expect(headerInner("wide").className).toContain("py-8");
		expect((outer.firstElementChild as HTMLElement).className).toContain(
			"py-16",
		);
	});

	test("a header without a backdrop keeps the plain gradient", () => {
		const { container } = render(
			<PageHeader title="Movie" description="2026" width="wide" />,
		);
		const outer = container.firstElementChild as HTMLElement;
		expect(outer.style.backgroundImage).not.toContain("url(");
	});
});
