import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PlaybackNextItem } from "@/lib/api/playback";
import type { PartySnapshot } from "@/lib/party/api";
import type { PartyRoom as PartyRoomType } from "@/lib/party/room";
import type { RealtimeMessage } from "@/lib/realtime";

// The player stands in as a box that shows what it was asked to play.
const players = vi.hoisted(
	() =>
		[] as Array<{
			mediaType: string;
			mediaId: number;
			startOverride?: number;
			nextOverride?: PlaybackNextItem | null;
			onNext: (next: PlaybackNextItem) => void;
			party?: PartyRoomType | null;
		}>,
);
vi.mock("@/components/player/VideoPlayer", () => ({
	default: (props: (typeof players)[number]) => {
		players.push(props);
		return (
			<div
				data-testid="player"
				data-item={`${props.mediaType}:${props.mediaId}`}
				data-start={String(props.startOverride)}
				data-next={props.nextOverride?.title ?? ""}
			/>
		);
	},
}));

const socket = vi.hoisted(() => ({
	handlers: new Set<(message: RealtimeMessage) => void>(),
	sent: [] as object[],
}));
vi.mock("@/contexts/RealtimeContext", () => ({
	useRealtime: () => ({
		send: (message: object) => {
			socket.sent.push(message);
			return true;
		},
		subscribe: (handler: (message: RealtimeMessage) => void) => {
			socket.handlers.add(handler);
			return () => socket.handlers.delete(handler);
		},
		onOpen: () => () => {},
		isOpen: () => false,
	}),
}));

vi.mock("@/lib/party/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/party/api")>();
	return {
		...actual,
		getParty: vi.fn(),
		getPartyQueue: vi.fn(),
		playNextInParty: vi.fn(async () => ({})),
		playQueued: vi.fn(async () => ({})),
		queueEpisodes: vi.fn(async () => {}),
		queueItems: vi.fn(async () => {}),
		moveParty: vi.fn(),
		listParties: vi.fn(async () => ({ parties: [], canHost: true })),
		createParty: vi.fn(),
		leaveParty: vi.fn(async () => {}),
		storedReactions: vi.fn(),
		setReactionReplay: vi.fn(async (enabled: boolean) => enabled),
		getInviteLink: vi.fn(async () => ({ inviteUrl: "x", qrCode: null })),
	};
});

import * as partyApi from "@/lib/party/api";
import PartyPlayRoute from "@/components/party/PartyPlayRoute";
import PartyVideoQueue from "@/components/party/PartyVideoQueue";
import PartyPanel from "@/components/party/PartyPanel";
import PartyStartDialog, {
	queueFields,
} from "@/components/party/PartyStartDialog";
import PartyExtras from "@/components/party/PartyExtras";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";

const mocked = vi.mocked(partyApi);

function snapshotFor(kind: "host" | "member" | "guest"): PartySnapshot {
	return {
		party: {
			id: 7,
			title: "Show S1E1",
			mediaType: "episode",
			mediaId: 101,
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
			canControl: kind !== "guest",
			isHost: kind === "host",
		},
		state: { paused: false, position: 40, rate: 1, at: 0, seq: 3, by: 1 },
		serverTime: 0,
		members: [],
		chat: [],
	};
}

const QUEUE = {
	partyId: 7,
	nowPlaying: null,
	queue: [
		{
			id: 31,
			status: "queued" as const,
			position: 0,
			memberId: 1,
			addedBy: "ana",
			mediaType: "episode" as const,
			mediaId: 102,
			item: {
				mediaType: "episode" as const,
				mediaId: 102,
				title: "The Second",
				subtitle: "Show S1E2",
				imageUrl: null,
			},
		},
	],
	pending: [],
	pendingCount: 0,
	approvalRequired: false,
	isHost: true,
	upNext: {
		mediaType: "episode" as const,
		mediaId: 102,
		title: "The Second",
		subtitle: "Show S1E2",
		imageUrl: null,
	},
};

function emit(message: Record<string, unknown>) {
	act(() =>
		socket.handlers.forEach((handler) =>
			handler(message as unknown as RealtimeMessage),
		),
	);
}

function movedTo(mediaId: number, title: string) {
	return {
		type: "party_moved",
		partyId: 7,
		party: { id: 7, mediaType: "episode", mediaId, title },
		state: {
			paused: false,
			position: 0,
			rate: 1,
			at: 1e12,
			seq: 4,
			by: null,
		},
		serverTime: 1,
	};
}

function makeRoom(kind: "host" | "member" | "guest") {
	const transport: PartyTransport = {
		send: () => true,
		subscribe: () => () => {},
		onOpen: () => () => {},
		isOpen: () => false,
	};
	return new PartyRoom(snapshotFor(kind), transport);
}

beforeEach(() => {
	players.length = 0;
	socket.handlers.clear();
	socket.sent.length = 0;
	vi.clearAllMocks();
	mocked.getPartyQueue.mockResolvedValue(QUEUE);
});

describe("a party across episodes", () => {
	it("swaps the host's player to the next episode the party moved to", async () => {
		mocked.getParty.mockResolvedValue(snapshotFor("host"));
		render(<PartyPlayRoute partyId={7} onExit={() => {}} />);
		const player = await screen.findByTestId("player");
		expect(player.dataset.item).toBe("episode:101");
		await waitFor(() =>
			expect(screen.getByTestId("player").dataset.next).toBe(
				"The Second Show S1E2",
			),
		);

		// The next item card asks the server to move the party.
		act(() =>
			players[players.length - 1].onNext({
				mediaType: "episode",
				mediaId: 102,
				title: "The Second",
			}),
		);
		expect(mocked.playNextInParty).toHaveBeenCalledWith(7);

		emit(movedTo(102, "Show S1E2"));
		const moved = screen.getByTestId("player");
		expect(moved.dataset.item).toBe("episode:102");
		// The new state starts later than now, so the new episode starts at its beginning.
		expect(moved.dataset.start).toBe("0");
		await waitFor(() =>
			expect(mocked.getPartyQueue).toHaveBeenCalledTimes(2),
		);
	});

	it("leaves the move to the server once the end of the episode was reported", async () => {
		mocked.getParty.mockResolvedValue(snapshotFor("host"));
		render(<PartyPlayRoute partyId={7} onExit={() => {}} />);
		await screen.findByTestId("player");
		const room = players[players.length - 1].party;
		expect(room?.reportFinished()).toBe(true);
		expect(socket.sent).toContainEqual({
			type: "party_finished",
			partyId: 7,
			mediaType: "episode",
			mediaId: 101,
		});
		// The next item countdown that runs out after the end does not move the party again.
		act(() =>
			players[players.length - 1].onNext({
				mediaType: "episode",
				mediaId: 102,
				title: "The Second",
			}),
		);
		expect(mocked.playNextInParty).not.toHaveBeenCalled();
	});

	it("lets members follow without moving the party themselves", async () => {
		mocked.getParty.mockResolvedValue(snapshotFor("member"));
		render(<PartyPlayRoute partyId={7} onExit={() => {}} />);
		await screen.findByTestId("player");
		act(() =>
			players[players.length - 1].onNext({
				mediaType: "episode",
				mediaId: 102,
				title: "The Second",
			}),
		);
		expect(mocked.playNextInParty).not.toHaveBeenCalled();
		expect(mocked.getPartyQueue).not.toHaveBeenCalled();
		emit(movedTo(102, "Show S1E2"));
		expect(screen.getByTestId("player").dataset.item).toBe("episode:102");
	});
});

describe("the video queue tab", () => {
	it("lets the host queue episodes, play one now and move on", async () => {
		const room = makeRoom("host");
		render(<PartyVideoQueue room={room} />);
		expect(await screen.findByText("The Second")).toBeTruthy();
		fireEvent.click(screen.getByLabelText("Queue these episodes"));
		await waitFor(() =>
			expect(mocked.queueEpisodes).toHaveBeenCalledWith(7, {
				scope: "season",
				count: null,
			}),
		);
		fireEvent.click(screen.getByLabelText("Play The Second now"));
		await waitFor(() =>
			expect(mocked.playQueued).toHaveBeenCalledWith(7, 31),
		);
		fireEvent.click(
			screen.getByRole("button", { name: /Play the next one now/ }),
		);
		await waitFor(() =>
			expect(mocked.playNextInParty).toHaveBeenCalledWith(7),
		);
	});

	it("shows members the queue without the host's buttons", async () => {
		render(<PartyVideoQueue room={makeRoom("member")} />);
		expect(await screen.findByText("The Second")).toBeTruthy();
		expect(screen.queryByLabelText("Play The Second now")).toBeNull();
		expect(screen.queryByLabelText("Queue these episodes")).toBeNull();
	});

	it("is not offered to guests of a video party", () => {
		render(<PartyPanel room={makeRoom("guest")} onClose={() => {}} />);
		expect(screen.queryByRole("tab", { name: /Queue/ })).toBeNull();
		render(<PartyPanel room={makeRoom("member")} onClose={() => {}} />);
		expect(screen.getByRole("tab", { name: /Queue/ })).toBeTruthy();
	});
});

describe("starting a party", () => {
	it("maps the queue choice to the request fields", () => {
		expect(queueFields("none")).toEqual({
			queueEpisodes: null,
			queueCount: null,
		});
		expect(queueFields("3")).toEqual({
			queueEpisodes: null,
			queueCount: 3,
		});
		expect(queueFields("season")).toEqual({
			queueEpisodes: "season",
			queueCount: null,
		});
	});

	it("starts at the file's quality and ends when the host leaves", async () => {
		mocked.listParties.mockResolvedValue({ canHost: true, parties: [] });
		const started = snapshotFor("host");
		mocked.createParty.mockResolvedValue(started);
		const onStarted = vi.fn();
		render(
			<PartyStartDialog
				mediaType="movie"
				mediaId={5}
				title="Heat"
				getPosition={() => 0}
				onClose={() => {}}
				onStarted={onStarted}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Start party" }));
		await waitFor(() => expect(onStarted).toHaveBeenCalledWith(started));
		expect(mocked.createParty).toHaveBeenCalledWith(
			expect.objectContaining({
				quality: null,
				endWhenHostLeaves: true,
			}),
		);
	});

	it("plays the title in the host's running party or queues it there", async () => {
		mocked.listParties.mockResolvedValue({
			canHost: true,
			parties: [
				{
					...(snapshotFor("host").party as partyApi.PartySummary),
					joined: true,
					invited: false,
					isHost: true,
					watching: 2,
				},
			],
		});
		const moved = snapshotFor("host");
		mocked.moveParty.mockResolvedValue(moved);
		const onStarted = vi.fn();
		render(
			<PartyStartDialog
				mediaType="movie"
				mediaId={5}
				title="Heat"
				getPosition={() => 0}
				onClose={() => {}}
				onStarted={onStarted}
			/>,
		);
		fireEvent.click(
			await screen.findByRole("button", { name: /Add to its queue/ }),
		);
		await waitFor(() =>
			expect(mocked.queueItems).toHaveBeenCalledWith(7, [
				{ mediaType: "movie", mediaId: 5 },
			]),
		);
		expect(await screen.findByText("In its queue")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: /Play it there/ }));
		await waitFor(() => expect(onStarted).toHaveBeenCalledWith(moved));
		expect(mocked.moveParty).toHaveBeenCalledWith(7, {
			mediaType: "movie",
			mediaId: 5,
		});
		// A movie has no episodes to queue.
		expect(screen.queryByLabelText("Episodes to queue")).toBeNull();
	});
});

describe("reaction replay", () => {
	it("follows the profile's stored choice and saves a change", async () => {
		mocked.storedReactions.mockResolvedValue({
			reactions: [{ kind: "heart", position: 3 }],
			canHost: false,
			showReactions: true,
		});
		const videoRef = { current: document.createElement("video") };
		render(
			<PartyExtras
				room={null}
				videoRef={videoRef}
				mediaType="movie"
				mediaId={5}
				title="Heat"
				controlsShown
				bottomOffset={0}
			/>,
		);
		const button = await screen.findByRole("button", {
			name: /Party reactions on/,
		});
		fireEvent.click(button);
		await waitFor(() =>
			expect(mocked.setReactionReplay).toHaveBeenCalledWith(false),
		);
		expect(
			await screen.findByRole("button", { name: /^Party reactions$/ }),
		).toBeTruthy();
	});
});
