import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import PageHeader from "@/components/PageHeader";
import {
	cardGridStyle,
	pageWidthClass,
	posterGridStyle,
} from "@/lib/pageLayout";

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
});
