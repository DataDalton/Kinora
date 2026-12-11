import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { usePreviewAudio } from "@/components/player/usePreviewAudio";

// Audio elements whose play() stays pending until the test resolves it.
interface FakeAudio {
	url: string;
	paused: boolean;
	volume: number;
	currentTime: number;
	duration: number;
	pause: () => void;
	play: () => Promise<void>;
	addEventListener: (name: string, handler: () => void) => void;
	resolvePlay: () => void;
}

let created: FakeAudio[] = [];

beforeEach(() => {
	created = [];
	vi.stubGlobal(
		"Audio",
		function FakeAudioConstructor(this: FakeAudio, url: string) {
			let resolvePending: () => void = () => {};
			Object.assign(this, {
				url,
				paused: true,
				volume: 1,
				currentTime: 0,
				duration: 30,
				pause: () => {
					this.paused = true;
				},
				play: () =>
					new Promise<void>((resolve) => {
						resolvePending = () => {
							this.paused = false;
							resolve();
						};
					}),
				addEventListener: () => {},
				resolvePlay: () => resolvePending(),
			});
			created.push(this);
		},
	);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("preview audio", () => {
	test("a second preview started while the first is loading stops the first", async () => {
		const { result } = renderHook(() => usePreviewAudio());
		let first: Promise<void> = Promise.resolve();
		let second: Promise<void> = Promise.resolve();
		act(() => {
			first = result.current.toggle(1, "https://cdn.example/1.mp3");
		});
		act(() => {
			second = result.current.toggle(2, "https://cdn.example/2.mp3");
		});
		await act(async () => {
			created[0].resolvePlay();
			created[1].resolvePlay();
			await Promise.all([first, second]);
		});
		expect(created[0].paused).toBe(true);
		expect(created[1].paused).toBe(false);
		expect(result.current.playingId).toBe(2);
	});

	test("unmounting while a preview is loading keeps it from playing", async () => {
		const { result, unmount } = renderHook(() => usePreviewAudio());
		let pending: Promise<void> = Promise.resolve();
		act(() => {
			pending = result.current.toggle(1, "https://cdn.example/1.mp3");
		});
		unmount();
		created[0].resolvePlay();
		await pending;
		expect(created[0].paused).toBe(true);
	});
});
