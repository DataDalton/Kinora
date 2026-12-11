import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import {
	pickNextFocus,
	useSpatialNavigation,
	type SpatialRect,
} from "@/hooks/useSpatialNavigation";
import { useModalDismiss } from "@/hooks/useModalDismiss";

function rect(
	left: number,
	top: number,
	width = 100,
	height = 100,
): SpatialRect {
	return { left, top, right: left + width, bottom: top + height };
}

describe("pickNextFocus", () => {
	// Two rows of three cards, with gaps between them.
	const grid = [
		rect(0, 0),
		rect(120, 0),
		rect(240, 0),
		rect(0, 140),
		rect(120, 140),
		rect(240, 140),
	];

	test("moves to the neighbour in each direction", () => {
		const from = grid[1];
		const others = grid.filter((entry) => entry !== from);
		expect(others[pickNextFocus(from, others, "right")]).toBe(grid[2]);
		expect(others[pickNextFocus(from, others, "left")]).toBe(grid[0]);
		expect(others[pickNextFocus(from, others, "down")]).toBe(grid[4]);
	});

	test("returns -1 when nothing lies in that direction", () => {
		const from = grid[0];
		const others = grid.filter((entry) => entry !== from);
		expect(pickNextFocus(from, others, "left")).toBe(-1);
		expect(pickNextFocus(from, others, "up")).toBe(-1);
	});

	test("prefers the item in the same row over a closer diagonal one", () => {
		const from = rect(0, 0);
		const sameRowFar = rect(300, 0);
		const diagonalNear = rect(120, 160);
		expect(pickNextFocus(from, [diagonalNear, sameRowFar], "right")).toBe(
			1,
		);
	});

	test("moving down from a wide button picks the card under its left edge", () => {
		const from = rect(0, 0, 400, 50);
		const cards = [rect(500, 100), rect(0, 100), rect(120, 100)];
		expect(pickNextFocus(from, cards, "down")).toBe(1);
	});
});

// Lays the buttons out on a grid by their data-x and data-y, since jsdom has no layout.
function placeButtons() {
	document.querySelectorAll<HTMLElement>("[data-x]").forEach((element) => {
		const x = Number(element.dataset.x);
		const y = Number(element.dataset.y);
		element.getBoundingClientRect = () =>
			({
				...rect(x * 120, y * 140),
				x: x * 120,
				y: y * 140,
				width: 100,
				height: 100,
				toJSON: () => ({}),
			}) as DOMRect;
	});
}

function Grid({ onBack }: { onBack: () => void }) {
	const ref = useSpatialNavigation({ onBack });
	return (
		<div ref={ref}>
			<button data-x="0" data-y="0">
				A
			</button>
			<button data-x="1" data-y="0">
				B
			</button>
			<button data-x="0" data-y="1">
				C
			</button>
			<div data-x="1" data-y="1" tabIndex={0} onClick={() => onBack()}>
				D
			</div>
		</div>
	);
}

describe("useSpatialNavigation", () => {
	test("arrow keys move focus between elements by position", () => {
		render(<Grid onBack={() => {}} />);
		placeButtons();
		screen.getByText("A").focus();
		fireEvent.keyDown(window, { key: "ArrowRight" });
		expect(document.activeElement).toBe(screen.getByText("B"));
		fireEvent.keyDown(window, { key: "ArrowDown" });
		expect(document.activeElement).toBe(screen.getByText("D"));
		fireEvent.keyDown(window, { key: "ArrowLeft" });
		expect(document.activeElement).toBe(screen.getByText("C"));
		fireEvent.keyDown(window, { key: "ArrowUp" });
		expect(document.activeElement).toBe(screen.getByText("A"));
	});

	test("an arrow key focuses the first element when nothing has focus", () => {
		render(<Grid onBack={() => {}} />);
		placeButtons();
		fireEvent.keyDown(window, { key: "ArrowDown" });
		expect(document.activeElement).toBe(screen.getByText("A"));
	});

	test("Enter clicks a focused element that is not a button", () => {
		const onBack = vi.fn();
		render(<Grid onBack={onBack} />);
		placeButtons();
		screen.getByText("D").focus();
		fireEvent.keyDown(window, { key: "Enter" });
		expect(onBack).toHaveBeenCalledTimes(1);
	});

	test("Escape and the remote Back key go back", () => {
		const onBack = vi.fn();
		render(<Grid onBack={onBack} />);
		fireEvent.keyDown(window, { key: "Escape" });
		fireEvent.keyDown(window, { key: "GoBack" });
		expect(onBack).toHaveBeenCalledTimes(2);
	});

	test("Escape closes an open popup instead of going back", () => {
		const onBack = vi.fn();
		function WithPopup() {
			const [open, setOpen] = useState(true);
			return (
				<>
					<Grid onBack={onBack} />
					{open && <Popup onClose={() => setOpen(false)} />}
				</>
			);
		}
		function Popup({ onClose }: { onClose: () => void }) {
			useModalDismiss({ onClose });
			return <div role="dialog">Popup</div>;
		}
		render(<WithPopup />);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByText("Popup")).toBeNull();
		expect(onBack).not.toHaveBeenCalled();
		fireEvent.keyDown(document, { key: "Escape" });
		expect(onBack).toHaveBeenCalledTimes(1);
	});

	test("left and right keys stay inside a text field", () => {
		function WithInput() {
			const ref = useSpatialNavigation();
			return (
				<div ref={ref}>
					<input aria-label="Query" defaultValue="abc" />
					<button>Next</button>
				</div>
			);
		}
		render(<WithInput />);
		const input = screen.getByLabelText("Query");
		input.focus();
		fireEvent.keyDown(input, { key: "ArrowRight" });
		expect(document.activeElement).toBe(input);
	});
});
