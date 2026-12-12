import { act, render, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import BackClosesOverlays from "@/components/BackClosesOverlays";

function touchScreen(coarse: boolean) {
	window.matchMedia = vi.fn().mockImplementation((query: string) => ({
		matches: coarse && query === "(pointer: coarse)",
		media: query,
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
	})) as unknown as typeof window.matchMedia;
}

// A dialog in the shape the app's dialogs use, closed by its Cancel button.
function Page({ onClosed }: { onClosed: () => void }) {
	const [open, setOpen] = useState(false);
	return (
		<>
			<BackClosesOverlays />
			<button onClick={() => setOpen(true)}>Open</button>
			{open && (
				<div className="fixed inset-0 flex items-center justify-center">
					<div className="max-w-md">
						<button
							onClick={() => {
								setOpen(false);
								onClosed();
							}}
						>
							Cancel
						</button>
					</div>
				</div>
			)}
		</>
	);
}

// jsdom lays nothing out, so every element reports no boxes. The component counts an
// overlay as open only when it has one.
const boxes = [{}] as unknown as DOMRectList;

describe("BackClosesOverlays", () => {
	let pushState: ReturnType<typeof vi.spyOn>;
	let back: ReturnType<typeof vi.spyOn>;

	beforeEach(() => {
		vi.spyOn(Element.prototype, "getClientRects").mockReturnValue(boxes);
		pushState = vi.spyOn(history, "pushState");
		back = vi.spyOn(history, "back").mockImplementation(() => {});
	});
	afterEach(() => {
		vi.restoreAllMocks();
	});

	test("going back closes the open dialog", async () => {
		touchScreen(true);
		const onClosed = vi.fn();
		const { getByText, queryByText } = render(<Page onClosed={onClosed} />);
		act(() => getByText("Open").click());
		await waitFor(() => expect(pushState).toHaveBeenCalledTimes(1));

		act(() => {
			window.dispatchEvent(new PopStateEvent("popstate"));
		});
		await waitFor(() => expect(queryByText("Cancel")).toBeNull());
		expect(onClosed).toHaveBeenCalledTimes(1);
		// The back gesture already removed the entry, so none is taken again.
		expect(back).not.toHaveBeenCalled();
	});

	test("closing the dialog by hand takes its history entry back", async () => {
		touchScreen(true);
		const { getByText } = render(<Page onClosed={() => {}} />);
		act(() => getByText("Open").click());
		await waitFor(() => expect(pushState).toHaveBeenCalledTimes(1));

		act(() => getByText("Cancel").click());
		await waitFor(() => expect(back).toHaveBeenCalledTimes(1));
	});

	test("does nothing with a mouse", async () => {
		touchScreen(false);
		const { getByText } = render(<Page onClosed={() => {}} />);
		act(() => getByText("Open").click());
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(pushState).not.toHaveBeenCalled();
	});
});
