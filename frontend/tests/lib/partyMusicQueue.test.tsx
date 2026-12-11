import {
	act,
	fireEvent,
	render,
	renderHook,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import PartyPanel from "@/components/party/PartyPanel";
import { usePartySongEnd } from "@/components/party/PartyMusicQueue";
import type { PartySnapshot } from "@/lib/party/api";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";
import type { RealtimeMessage } from "@/lib/realtime";

const guestHttp = vi.hoisted(() => ({
	get: vi.fn(),
	post: vi.fn(),
	delete: vi.fn(),
	interceptors: { response: { use: vi.fn() } },
}));
vi.mock("axios", () => ({
	default: { create: () => guestHttp },
	create: () => guestHttp,
}));
vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("@/lib/party/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/party/api")>();
	return {
		...actual,
		getInviteLink: vi.fn(async () => ({ inviteUrl: "x", qrCode: null })),
	};
});

const client = vi.mocked(api);

function song(id: number, title = `Song ${id}`) {
	return {
		id,
		title,
		artistName: "Band",
		albumTitle: "Record",
		albumId: 9,
		coverUrl: null,
		durationSeconds: 200,
		explicit: false,
	};
}

function entry(id: number, trackId: number, status: string, memberId = 2) {
	return {
		id,
		status,
		position: id,
		memberId,
		addedBy: "Sam",
		addedAt: null,
		track: song(trackId),
	};
}

function makeRoom(kind: "host" | "member" | "guest", mediaType = "track") {
	const handlers = new Set<(message: RealtimeMessage) => void>();
	const transport: PartyTransport = {
		send: () => true,
		subscribe: (handler) => {
			handlers.add(handler);
			return () => handlers.delete(handler);
		},
		onOpen: () => () => {},
		isOpen: () => false,
	};
	const snapshot = {
		party: {
			id: 7,
			title: "Friday",
			mediaType,
			mediaId: 11,
			hostName: "ana",
			hostUserId: 1,
			locked: false,
			hasPin: false,
			guestControl: false,
			quality: null,
			createdAt: null,
			active: true,
		},
		me: {
			memberId: kind === "host" ? 1 : 2,
			kind,
			name: kind === "host" ? "ana" : "Sam",
			canControl: kind === "host",
			isHost: kind === "host",
		},
		state: { paused: false, position: 0, rate: 1, at: 0, seq: 0, by: null },
		serverTime: 0,
		members: [],
		chat: [],
	} as unknown as PartySnapshot;
	const room = new PartyRoom(snapshot, transport);
	const emit = (message: RealtimeMessage) =>
		act(() => handlers.forEach((handler) => handler(message)));
	return { room, emit };
}

const QUEUE = {
	partyId: 7,
	approvalRequired: true,
	nowPlaying: entry(1, 11, "playing", 1),
	queue: [entry(2, 12, "queued"), entry(3, 13, "queued", 1)],
	pending: [entry(4, 14, "pending")],
	pendingCount: 1,
};

beforeEach(() => {
	vi.clearAllMocks();
	client.get.mockImplementation(async (url: string) => {
		if (url === "/music/party/7/queue") return { data: QUEUE };
		if (url === "/music/party/7/search")
			return { data: { tracks: [song(12), song(20, "New one")] } };
		return { data: {} };
	});
	client.post.mockResolvedValue({ data: {} });
	client.put.mockResolvedValue({ data: {} });
	client.patch.mockResolvedValue({ data: {} });
	client.delete.mockResolvedValue({ data: {} });
});

function openQueue(kind: "host" | "member" | "guest", guestToken?: string) {
	const { room, emit } = makeRoom(kind);
	render(
		<PartyPanel room={room} onClose={() => {}} guestToken={guestToken} />,
	);
	fireEvent.click(screen.getByRole("tab", { name: "Queue" }));
	return { room, emit };
}

describe("party song queue", () => {
	test("only a music party has a song queue, and guests see no other queue", () => {
		client.get.mockResolvedValue({
			data: { queue: [], pending: [], upNext: null, isHost: true },
		});
		const guest = makeRoom("guest", "movie");
		const { unmount } = render(
			<PartyPanel room={guest.room} onClose={() => {}} />,
		);
		expect(screen.queryByRole("tab", { name: "Queue" })).toBeNull();
		unmount();
		const { room } = makeRoom("host", "movie");
		render(<PartyPanel room={room} onClose={() => {}} />);
		fireEvent.click(screen.getByRole("tab", { name: "Queue" }));
		expect(screen.queryByLabelText("Find a song to add")).toBeNull();
	});

	test("the host approves, rejects, orders and skips", async () => {
		openQueue("host");
		const pending = await screen.findByRole("region", {
			name: "Waiting for approval",
		});
		expect(within(pending).getByText("Waiting for you")).toBeTruthy();
		fireEvent.click(
			within(pending).getByRole("button", { name: "Approve Song 14" }),
		);
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith(
				"/music/party/7/queue/4/approve",
			),
		);
		fireEvent.click(
			within(pending).getByRole("button", { name: "Reject Song 14" }),
		);
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith(
				"/music/party/7/queue/4/reject",
			),
		);

		const upNext = screen.getByRole("region", { name: "Up next" });
		fireEvent.click(
			within(upNext).getByRole("button", { name: "Move Song 13 up" }),
		);
		await waitFor(() =>
			expect(client.put).toHaveBeenCalledWith(
				"/music/party/7/queue/order",
				{
					itemIds: [3, 2],
				},
			),
		);
		fireEvent.keyDown(within(upNext).getAllByRole("listitem")[0], {
			key: "ArrowDown",
			altKey: true,
		});
		await waitFor(() => expect(client.put).toHaveBeenCalledTimes(2));

		fireEvent.click(
			screen.getByRole("button", { name: "Play the next song" }),
		);
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith(
				"/music/party/7/queue/next",
			),
		);

		fireEvent.click(
			screen.getByRole("switch", { name: /Approve songs first/ }),
		);
		await waitFor(() =>
			expect(client.patch).toHaveBeenCalledWith(
				"/music/party/7/queue/settings",
				{ approvalRequired: false },
			),
		);
	});

	test("a member searches, adds songs and removes only their own", async () => {
		const { emit } = openQueue("member");
		const upNext = await screen.findByRole("region", { name: "Up next" });
		// Song 12 is the member's own, song 13 the host's.
		expect(
			within(upNext).getByRole("button", { name: "Remove Song 12" }),
		).toBeTruthy();
		expect(
			within(upNext).queryByRole("button", { name: "Remove Song 13" }),
		).toBeNull();
		expect(
			within(upNext).queryByRole("button", { name: /^Move/ }),
		).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Play the next song" }),
		).toBeNull();
		expect(screen.getByText("Waiting for the host")).toBeTruthy();

		fireEvent.change(screen.getByLabelText("Find a song to add"), {
			target: { value: "new" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Search songs" }));
		const found = await screen.findByRole("list", { name: "Songs found" });
		// A song already queued cannot be added twice.
		expect(
			(
				within(found).getByRole("button", {
					name: "Add Song 12",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		fireEvent.click(
			within(found).getByRole("button", { name: "Add New one" }),
		);
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith("/music/party/7/queue", {
				trackIds: [20],
			}),
		);
		expect(client.get).toHaveBeenCalledWith("/music/party/7/search", {
			params: { q: "new" },
		});

		fireEvent.click(
			within(upNext).getByRole("button", { name: "Remove Song 12" }),
		);
		await waitFor(() =>
			expect(client.delete).toHaveBeenCalledWith(
				"/music/party/7/queue/2",
			),
		);

		// A change from anyone reloads the queue.
		const loads = client.get.mock.calls.filter(
			([url]) => url === "/music/party/7/queue",
		).length;
		emit({ type: "party_queue", partyId: 7, queue: {} } as RealtimeMessage);
		await waitFor(() =>
			expect(
				client.get.mock.calls.filter(
					([url]) => url === "/music/party/7/queue",
				).length,
			).toBe(loads + 1),
		);
		// Messages of other parties are left alone.
		emit({ type: "party_queue", partyId: 8 } as RealtimeMessage);
		expect(
			client.get.mock.calls.filter(
				([url]) => url === "/music/party/7/queue",
			).length,
		).toBe(loads + 1);
	});

	test("a guest uses the guest routes with the party token", async () => {
		guestHttp.get.mockImplementation(async (url: string) =>
			url === "/music/party/guest/queue"
				? { data: { ...QUEUE, pending: [], pendingCount: 1 } }
				: { data: { tracks: [song(30, "Guest pick")] } },
		);
		guestHttp.post.mockResolvedValue({ data: { added: 1 } });
		openQueue("guest", "tok-1");
		expect(
			await screen.findByText("1 song from others waits for the host."),
		).toBeTruthy();
		expect(guestHttp.get).toHaveBeenCalledWith("/music/party/guest/queue", {
			headers: { "X-Party-Guest": "tok-1" },
		});
		fireEvent.change(screen.getByLabelText("Find a song to add"), {
			target: { value: "pick" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Search songs" }));
		fireEvent.click(
			await screen.findByRole("button", { name: "Add Guest pick" }),
		);
		await waitFor(() =>
			expect(guestHttp.post).toHaveBeenCalledWith(
				"/music/party/guest/queue",
				{ trackIds: [30] },
				{ headers: { "X-Party-Guest": "tok-1" } },
			),
		);
		expect(client.get).not.toHaveBeenCalled();
	});

	test("a refused add shows the server's reason", async () => {
		client.post.mockRejectedValue({
			response: { data: { detail: "Guests add at most 10 songs." } },
		});
		openQueue("member");
		fireEvent.change(await screen.findByLabelText("Find a song to add"), {
			target: { value: "new" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Search songs" }));
		fireEvent.click(
			await screen.findByRole("button", { name: "Add New one" }),
		);
		expect(
			await screen.findByText("Guests add at most 10 songs."),
		).toBeTruthy();
	});
});

describe("party track", () => {
	test("follows the host's move to the next song", () => {
		const { room } = makeRoom("member");
		room.receive({
			type: "party_moved",
			partyId: 7,
			party: { id: 7, mediaType: "track", mediaId: 12, title: "Song 12" },
			state: {
				paused: true,
				position: 0,
				rate: 1,
				at: 1,
				seq: 0,
				by: null,
			},
			serverTime: 1,
		} as unknown as RealtimeMessage);
		const party = room.getView().party as {
			mediaId: number;
			title: string;
		};
		expect(party.mediaId).toBe(12);
		expect(party.title).toBe("Song 12");
		// The new item's state is taken even with a sequence number the room already saw.
		expect(room.getView().state.paused).toBe(true);
	});

	test("the host's player moves the party on when its song ends", async () => {
		const { room } = makeRoom("host");
		renderHook(() => usePartySongEnd(room, true));
		const video = document.createElement("video");
		const audio = document.createElement("audio");
		document.body.append(video, audio);
		audio.dispatchEvent(new Event("ended"));
		expect(client.post).not.toHaveBeenCalled();
		video.dispatchEvent(new Event("ended"));
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith(
				"/music/party/7/queue/next",
			),
		);
		video.remove();
		audio.remove();
	});

	test("members and movie parties never move the party", () => {
		const member = makeRoom("member");
		renderHook(() => usePartySongEnd(member.room, true));
		const movie = makeRoom("host", "movie");
		renderHook(() => usePartySongEnd(movie.room, false));
		const video = document.createElement("video");
		document.body.append(video);
		video.dispatchEvent(new Event("ended"));
		expect(client.post).not.toHaveBeenCalled();
		video.remove();
	});
});
