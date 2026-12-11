import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import SeekBar from "@/components/player/SeekBar";
import type { PlaybackThumbnails } from "@/lib/api/playback";

const THUMBNAILS: PlaybackThumbnails = {
	interval: 10,
	columns: 10,
	rows: 10,
	tileWidth: 160,
	tileHeight: 90,
	sheets: ["/stream/s/thumbs/0.webp?t=tok", "/stream/s/thumbs/1.webp?t=tok"],
};

const CHAPTERS = [
	{ start: 0, end: 300, title: "Opening" },
	{ start: 300, end: 1000, title: "The heist" },
];

// jsdom has no layout, so the bar reports a fixed 1000 pixel width.
function renderBar(props: Partial<Parameters<typeof SeekBar>[0]> = {}) {
	const onSeek = vi.fn();
	const onScrubChange = vi.fn();
	const utils = render(
		<SeekBar
			currentTime={0}
			duration={1000}
			bufferedEnd={0}
			chapters={CHAPTERS}
			thumbnails={THUMBNAILS}
			onSeek={onSeek}
			onScrubChange={onScrubChange}
			{...props}
		/>,
	);
	const slider = screen.getByRole("slider", { name: "Seek" });
	slider.getBoundingClientRect = () =>
		({
			left: 0,
			top: 0,
			width: 1000,
			height: 20,
			right: 1000,
			bottom: 20,
		}) as DOMRect;
	return { ...utils, slider, onSeek, onScrubChange };
}

function thumbnail() {
	return screen.queryByTestId("seek-thumbnail") as HTMLElement | null;
}

afterEach(() => {
	vi.useRealTimers();
});

describe("seek bar previews", () => {
	test("hover shows the tile, time and chapter name under the pointer", () => {
		const { slider } = renderBar();
		fireEvent.pointerMove(slider, { clientX: 455 });
		const tile = thumbnail();
		expect(tile).toBeTruthy();
		// 455 seconds is tile 45, row 4 and column 5 of the first sheet.
		expect(tile!.style.backgroundImage).toContain(
			"/stream/s/thumbs/0.webp",
		);
		expect(tile!.style.backgroundPosition).toBe("-800px -360px");
		expect(slider.textContent).toContain("7:35");
		expect(slider.textContent).toContain("The heist");

		fireEvent.pointerLeave(slider);
		expect(thumbnail()).toBeNull();
	});

	test("touch scrubbing previews while dragging and seeks on release", () => {
		const { slider, onSeek, onScrubChange } = renderBar();
		fireEvent.pointerDown(slider, { clientX: 100, pointerType: "touch" });
		expect(onScrubChange).toHaveBeenLastCalledWith(true);
		expect(thumbnail()).toBeTruthy();
		fireEvent.pointerMove(slider, { clientX: 150, pointerType: "touch" });
		expect(slider.textContent).toContain("2:30");
		fireEvent.pointerUp(slider, { clientX: 150, pointerType: "touch" });
		expect(onSeek).toHaveBeenCalledWith(150);
		expect(onScrubChange).toHaveBeenLastCalledWith(false);
		expect(thumbnail()).toBeNull();
	});

	test("a seek from keys or a remote shows the new position for a moment", () => {
		vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
		const { rerender } = renderBar({ currentTime: 100 });
		expect(thumbnail()).toBeNull();
		// Normal playback moves in small steps and shows nothing.
		rerender(
			<SeekBar
				currentTime={101}
				duration={1000}
				bufferedEnd={0}
				thumbnails={THUMBNAILS}
				onSeek={() => {}}
			/>,
		);
		expect(thumbnail()).toBeNull();
		rerender(
			<SeekBar
				currentTime={111}
				duration={1000}
				bufferedEnd={0}
				thumbnails={THUMBNAILS}
				onSeek={() => {}}
			/>,
		);
		expect(thumbnail()!.style.backgroundPosition).toBe("-160px -90px");
		act(() => {
			vi.advanceTimersByTime(2000);
		});
		expect(thumbnail()).toBeNull();
	});

	test("without sheets only the time and chapter show", () => {
		const { slider } = renderBar({ thumbnails: null });
		fireEvent.pointerMove(slider, { clientX: 100 });
		expect(thumbnail()).toBeNull();
		expect(slider.textContent).toContain("1:40");
		expect(slider.textContent).toContain("Opening");
	});

	test("chapter marks carry their names", () => {
		renderBar();
		const marks = screen.getAllByTestId("chapter-mark");
		expect(marks).toHaveLength(1);
		expect(marks[0].getAttribute("title")).toBe("The heist");
		expect(marks[0].style.left).toBe("30%");
	});
});
