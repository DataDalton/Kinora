import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, test, vi } from "vitest";
import RemoteControlView from "@/components/remote/RemoteControlView";
import {
	SnapshotStore,
	estimatedPosition,
	type RemoteController,
} from "@/lib/remote/controllers";
import type { RemoteCommand, RemoteState } from "@/lib/remote/types";
import { playingState } from "./remoteSupport";

function fakeController(
	state: RemoteState | null,
	kind: RemoteController["kind"] = "tv",
) {
	const store = new SnapshotStore({
		state,
		receivedAt: Date.now(),
		gone: false,
	});
	const send = vi.fn((_command: RemoteCommand) => Promise.resolve());
	const controller: RemoteController = {
		key: "device:tv",
		name: "Living room TV",
		kind,
		subscribe: store.subscribe,
		getSnapshot: store.get,
		send,
		dispose: vi.fn(),
	};
	return { controller, store, send };
}

function renderView(
	state: RemoteState | null = playingState({ paused: true }),
) {
	const parts = fakeController(state);
	const onClose = vi.fn();
	render(
		<RemoteControlView controller={parts.controller} onClose={onClose} />,
	);
	return { ...parts, onClose };
}

describe("remote control view", () => {
	test("shows the device and what it plays", () => {
		renderView();
		expect(screen.getByText("Living room TV")).toBeTruthy();
		expect(screen.getByText("Pilot")).toBeTruthy();
		expect(screen.getByText("Season 1, episode 1")).toBeTruthy();
	});

	test("play, pause, skip, next episode and stop send commands", () => {
		const { send, store } = renderView();
		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect(send).toHaveBeenLastCalledWith({ command: "play" });

		fireEvent.click(
			screen.getByRole("button", { name: "Forward 10 seconds" }),
		);
		expect(send).toHaveBeenLastCalledWith({
			command: "seek",
			position: 610,
		});
		fireEvent.click(
			screen.getByRole("button", { name: "Back 10 seconds" }),
		);
		expect(send).toHaveBeenLastCalledWith({
			command: "seek",
			position: 590,
		});

		fireEvent.click(screen.getByRole("button", { name: "Next episode" }));
		expect(send).toHaveBeenLastCalledWith({ command: "next" });
		fireEvent.click(screen.getByRole("button", { name: "Stop" }));
		expect(send).toHaveBeenLastCalledWith({ command: "stop" });

		act(() =>
			store.set({
				state: playingState({ paused: false }),
				receivedAt: Date.now(),
			}),
		);
		fireEvent.click(screen.getByRole("button", { name: "Pause" }));
		expect(send).toHaveBeenLastCalledWith({ command: "pause" });
	});

	test("the controlled device's skip button and next episode card", () => {
		const { send, store } = renderView(
			playingState({ skip: { kind: "intro", end: 95 } }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Skip intro" }));
		expect(send).toHaveBeenLastCalledWith({
			command: "seek",
			position: 95,
		});
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();

		act(() =>
			store.set({
				state: playingState({
					skip: null,
					upNext: {
						title: "Episode 2",
						imageUrl: "https://image.example/still.jpg",
						secondsLeft: 7,
					},
				}),
				receivedAt: Date.now(),
			}),
		);
		expect(screen.queryByRole("button", { name: "Skip intro" })).toBeNull();
		const card = screen.getByRole("region", { name: "Up next" });
		expect(card.textContent).toContain("Up next in 7 seconds");
		expect(card.textContent).toContain("Episode 2");
		fireEvent.click(screen.getByRole("button", { name: "Play now" }));
		expect(send).toHaveBeenLastCalledWith({ command: "next" });
		fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
		expect(send).toHaveBeenLastCalledWith({ command: "cancelNext" });

		act(() =>
			store.set({
				state: playingState({
					upNext: {
						title: "Episode 2",
						imageUrl: null,
						secondsLeft: null,
					},
				}),
				receivedAt: Date.now(),
			}),
		);
		expect(
			screen.getByRole("region", { name: "Up next" }).textContent,
		).not.toContain("seconds");
	});

	test("volume and mute send commands, the slider once it rests", async () => {
		const { send } = renderView();
		fireEvent.click(screen.getByRole("button", { name: "Mute" }));
		expect(send).toHaveBeenLastCalledWith({
			command: "volume",
			muted: true,
		});

		const slider = screen.getByRole("slider", { name: "Volume" });
		fireEvent.change(slider, { target: { value: "0.3" } });
		fireEvent.change(slider, { target: { value: "0.4" } });
		await waitFor(() =>
			expect(send).toHaveBeenLastCalledWith({
				command: "volume",
				volume: 0.4,
			}),
		);
		expect(
			send.mock.calls.filter(
				([command]) =>
					(command as { volume?: number }).volume !== undefined,
			),
		).toHaveLength(1);
	});

	test("audio and subtitle tracks are chosen from dropdowns", () => {
		const { send } = renderView();
		fireEvent.click(screen.getByRole("button", { name: "Audio track" }));
		fireEvent.click(screen.getByRole("option", { name: "Japanese" }));
		expect(send).toHaveBeenLastCalledWith({ command: "audio", index: 2 });

		fireEvent.click(screen.getByRole("button", { name: "Subtitles" }));
		fireEvent.click(screen.getByRole("option", { name: "English" }));
		expect(send).toHaveBeenLastCalledWith({
			command: "subtitle",
			index: 3,
		});
	});

	test("turning subtitles off sends a subtitle command without an index", () => {
		const { send } = renderView(playingState({ subtitleIndex: 3 }));
		fireEvent.click(screen.getByRole("button", { name: "Subtitles" }));
		fireEvent.click(screen.getByRole("option", { name: "Off" }));
		expect(send).toHaveBeenLastCalledWith({ command: "subtitle" });
	});

	test("a refused command shows a plain message", async () => {
		const { send } = renderView();
		send.mockRejectedValueOnce(
			new AxiosError("gone", "ERR_BAD_REQUEST", undefined, undefined, {
				status: 404,
				statusText: "",
				headers: {},
				config: { headers: new AxiosHeaders() },
				data: {},
			}),
		);
		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect((await screen.findByRole("alert")).textContent).toBe(
			"That device closed Kinora or went offline.",
		);
	});

	test("idle and departed devices say so", () => {
		const { store } = renderView(null);
		expect(
			screen.getByText("Nothing is playing on Living room TV."),
		).toBeTruthy();
		act(() => store.set({ gone: true }));
		expect(
			screen.getByText("Living room TV is no longer available."),
		).toBeTruthy();
	});

	test("Escape and the close button close the remote", () => {
		const { onClose } = renderView();
		fireEvent.keyDown(document, { key: "Escape" });
		expect(onClose).toHaveBeenCalledTimes(1);
		fireEvent.click(screen.getByRole("button", { name: "Close remote" }));
		expect(onClose).toHaveBeenCalledTimes(2);
	});

	test("the position moves on between reports while playing", () => {
		const snapshot = {
			state: playingState({ position: 100, paused: false }),
			receivedAt: 1000,
			gone: false,
		};
		expect(estimatedPosition(snapshot, 6000)).toBe(105);
		expect(
			estimatedPosition(
				{
					...snapshot,
					state: playingState({ position: 100, paused: true }),
				},
				6000,
			),
		).toBe(100);
	});
});
