import { fireEvent, screen } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, test, vi } from "vitest";
import TrackList from "@/components/music/TrackList";
import { renderWithClient } from "../renderWithClient";
import { trackCard } from "./musicFixtures";

const player = vi.hoisted(() => ({
	current: null as { id: number } | null,
	playing: false,
	toggle: vi.fn(),
	playQueue: vi.fn(),
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ ...player }),
}));
const rendered = vi.hoisted(() => [] as number[]);
vi.mock("@/components/music/MusicActions", () => ({
	MusicItemMenu: ({ item }: { item: { id: number } }) => {
		rendered.push(item.id);
		return null;
	},
}));

const tracks = [1, 2, 3].map((id) =>
	trackCard(id, { coverUrl: `/cover${id}.jpg` }),
);

beforeEach(() => {
	player.current = null;
	player.playing = false;
	player.playQueue.mockReset();
	rendered.length = 0;
});

function dataTransfer() {
	const data = new Map<string, string>();
	return {
		setData: (type: string, value: string) => data.set(type, value),
		getData: (type: string) => data.get(type) ?? "",
	};
}

describe("track list", () => {
	test("covers load once they come near the screen", () => {
		renderWithClient(<TrackList tracks={tracks} label="Songs" />);
		for (const cover of document.querySelectorAll("img"))
			expect(cover.getAttribute("loading")).toBe("lazy");
	});

	test("a row is dragged onto another", () => {
		const onMove = vi.fn();
		renderWithClient(
			<TrackList tracks={tracks} label="Songs" onMove={onMove} />,
		);
		const rows = screen.getAllByRole("listitem");
		const transfer = { dataTransfer: dataTransfer() };
		fireEvent.dragStart(rows[0], transfer);
		expect(rows[0].className).toContain("opacity-50");
		fireEvent.dragOver(rows[2], transfer);
		expect(rows[2].className).toContain("ring-2");
		fireEvent.drop(rows[2], transfer);
		expect(onMove).toHaveBeenCalledWith(0, 2);
		expect(rows[2].className).not.toContain("ring-2");
	});

	test("Alt with the arrow keys moves the focused row", () => {
		const onMove = vi.fn();
		renderWithClient(
			<TrackList tracks={tracks} label="Songs" onMove={onMove} />,
		);
		const rows = screen.getAllByRole("listitem");
		expect(rows[1].tabIndex).toBe(0);
		fireEvent.keyDown(rows[1], { key: "ArrowUp", altKey: true });
		fireEvent.keyDown(rows[1], { key: "ArrowDown", altKey: true });
		fireEvent.keyDown(rows[0], { key: "ArrowUp", altKey: true });
		fireEvent.keyDown(rows[1], { key: "ArrowDown" });
		expect(onMove.mock.calls).toEqual([
			[1, 0],
			[1, 2],
		]);
	});

	test("a song that starts renders only its own row", () => {
		const { rerender, queryClient } = renderWithClient(
			<TrackList tracks={tracks} label="Songs" />,
		);
		fireEvent.click(screen.getByRole("button", { name: "Play Song 2" }));
		expect(player.playQueue.mock.calls[0][1]).toBe(1);
		player.current = { id: 2 };
		player.playing = true;
		rendered.length = 0;
		rerender(
			<QueryClientProvider client={queryClient}>
				<TrackList tracks={tracks} label="Songs" />
			</QueryClientProvider>,
		);
		expect(
			screen.getByRole("button", { name: "Pause Song 2" }),
		).toBeTruthy();
		expect(rendered).toEqual([2]);
	});
});
