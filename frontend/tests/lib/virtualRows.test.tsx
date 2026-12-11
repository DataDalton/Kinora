import { useRef } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { useVirtualRows } from "@/hooks/useVirtualRows";

const ROW_HEIGHT = 50;
const VIEWPORT_HEIGHT = 200;

// jsdom has no layout, so the scroll element reports a fixed viewport size.
function sizeViewport(element: HTMLDivElement | null) {
	if (!element) return;
	Object.defineProperty(element, "clientWidth", {
		configurable: true,
		value: 300,
	});
	Object.defineProperty(element, "clientHeight", {
		configurable: true,
		value: VIEWPORT_HEIGHT,
	});
}

function List({ count }: { count: number }) {
	const scrollRef = useRef<HTMLDivElement | null>(null);
	const rows = useVirtualRows({
		count,
		getScrollElement: () => scrollRef.current,
		estimateSize: () => ROW_HEIGHT,
		overscan: 2,
	});
	return (
		<div
			data-testid="viewport"
			ref={(element) => {
				sizeViewport(element);
				scrollRef.current = element;
			}}
			style={{ overflow: "auto", height: VIEWPORT_HEIGHT }}
		>
			<div data-testid="spacer" style={{ height: rows.totalSize }}>
				{rows.virtualItems.map((row) => (
					<p key={row.key} data-start={row.start}>
						Row {row.index}
					</p>
				))}
			</div>
		</div>
	);
}

function shownRows() {
	return screen.queryAllByText(/^Row \d+$/).map((row) => row.textContent);
}

describe("virtual rows", () => {
	test("renders the rows in view plus the overscan and sizes the spacer", () => {
		render(<List count={100} />);
		expect(screen.getByTestId("spacer").style.height).toBe(
			`${100 * ROW_HEIGHT}px`,
		);
		const rows = shownRows();
		expect(rows[0]).toBe("Row 0");
		expect(rows.length).toBeGreaterThan(VIEWPORT_HEIGHT / ROW_HEIGHT);
		expect(rows.length).toBeLessThan(100);
	});

	test("scrolling moves the rendered rows", () => {
		render(<List count={100} />);
		const viewport = screen.getByTestId("viewport");
		act(() => {
			viewport.scrollTop = 40 * ROW_HEIGHT;
			fireEvent.scroll(viewport);
		});
		const rows = shownRows();
		expect(rows).toContain("Row 40");
		expect(rows).not.toContain("Row 0");
	});

	test("a new count resizes the spacer and the rows", () => {
		const { rerender } = render(<List count={100} />);
		rerender(<List count={3} />);
		expect(screen.getByTestId("spacer").style.height).toBe(
			`${3 * ROW_HEIGHT}px`,
		);
		expect(shownRows()).toEqual(["Row 0", "Row 1", "Row 2"]);
	});
});
