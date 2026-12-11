import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PartySnapshot } from "@/lib/party/api";
import type { RealtimeMessage } from "@/lib/realtime";

// The player stands in as a box that keeps the props it was given.
const players = vi.hoisted(
	() => [] as Array<{ onExit: () => void; mediaId: number }>,
);
vi.mock("@/components/player/VideoPlayer", () => ({
	default: (props: (typeof players)[number]) => {
		players.push(props);
		return <div data-testid="player" />;
	},
}));

vi.mock("@/contexts/RealtimeContext", () => ({
	useRealtime: () => ({
		send: () => true,
		subscribe: () => () => {},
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
		listParties: vi.fn(async () => ({ parties: [], canHost: true })),
		createParty: vi.fn(),
		updateParty: vi.fn(async () => ({})),
		endParty: vi.fn(async () => {}),
		leaveParty: vi.fn(async () => {}),
		getInviteLink: vi.fn(async () => ({ inviteUrl: "x", qrCode: null })),
	};
});

import * as partyApi from "@/lib/party/api";
import PartyClosingBanner from "@/components/party/PartyClosingBanner";
import PartyPanel from "@/components/party/PartyPanel";
import PartyPlayRoute from "@/components/party/PartyPlayRoute";
import PartyStartDialog from "@/components/party/PartyStartDialog";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";

const mocked = vi.mocked(partyApi);

// The server clock runs this many seconds ahead of the local one.
const SERVER_AHEAD = 500;

function snapshotFor(
	kind: "host" | "member" | "guest",
	endWhenHostLeaves = true,
): PartySnapshot {
	return {
		party: {
			id: 7,
			title: "Heat",
			mediaType: "movie",
			mediaId: 3,
			hostName: "ana",
			hostUserId: 1,
			locked: false,
			hasPin: false,
			guestControl: false,
			quality: "1080",
			createdAt: null,
			active: true,
			rules: {
				allowGuests: true,
				guestControl: false,
				quality: "1080",
				maxGuests: null,
				locked: false,
				hasPin: false,
				endWhenHostLeaves,
			},
		},
		me: {
			memberId: kind === "host" ? 1 : 2,
			kind,
			name: kind === "host" ? "ana" : "Sam",
			canControl: kind !== "guest",
			isHost: kind === "host",
		},
		state: { paused: true, position: 0, rate: 1, at: 0, seq: 0, by: null },
		serverTime: Date.now() / 1000 + SERVER_AHEAD,
		members: [],
		chat: [],
		closing: null,
	};
}

function makeRoom(kind: "host" | "member" | "guest") {
	const sent: Array<Record<string, unknown>> = [];
	const transport: PartyTransport = {
		send: (message) => {
			sent.push(message as Record<string, unknown>);
			return true;
		},
		subscribe: () => () => {},
		onOpen: () => () => {},
		isOpen: () => false,
	};
	return { room: new PartyRoom(snapshotFor(kind), transport), sent };
}

function closing(room: PartyRoom, reason: "finished" | "idle" | null) {
	const serverNow = Date.now() / 1000 + SERVER_AHEAD;
	act(() =>
		room.receive({
			type: "party_closing",
			partyId: 7,
			closing: reason ? { reason, endsAt: serverNow + 600 } : null,
			serverTime: serverNow,
		} as unknown as RealtimeMessage),
	);
}

beforeEach(() => {
	players.length = 0;
	vi.clearAllMocks();
	mocked.getPartyQueue.mockResolvedValue({
		partyId: 7,
		nowPlaying: null,
		queue: [],
		pending: [],
		pendingCount: 0,
		approvalRequired: false,
		isHost: true,
		upNext: null,
	});
});

describe("the start dialog", () => {
	it("sends the player's quality and the When I leave choice", async () => {
		mocked.createParty.mockResolvedValue(snapshotFor("host"));
		render(
			<PartyStartDialog
				mediaType="movie"
				mediaId={5}
				title="Heat"
				getPosition={() => 12}
				quality="720"
				onClose={() => {}}
				onStarted={() => {}}
			/>,
		);
		expect(
			screen.queryByRole("button", { name: "Most guests" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "Time limit" })).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Guest quality" }),
		).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "When I leave" }));
		fireEvent.click(
			screen.getByRole("option", { name: "Keep it running" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Start party" }));
		await waitFor(() => expect(mocked.createParty).toHaveBeenCalled());
		const body = mocked.createParty.mock.calls[0][0];
		expect(body).toMatchObject({
			mediaType: "movie",
			mediaId: 5,
			allowGuests: true,
			guestControl: false,
			quality: "720",
			endWhenHostLeaves: false,
			pin: null,
			position: 12,
		});
		expect(body).not.toHaveProperty("maxGuests");
		expect(body).not.toHaveProperty("durationMinutes");
	});
});

describe("the party tab", () => {
	it("saves When I leave and keeps the guest limit without a time limit", async () => {
		const { room } = makeRoom("host");
		render(<PartyPanel room={room} onClose={() => {}} />);
		fireEvent.click(screen.getByRole("tab", { name: /Party/ }));
		expect(
			screen.getByRole("button", { name: "Most guests" }),
		).toBeTruthy();
		expect(screen.queryByRole("button", { name: "Time limit" })).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Guest quality" }),
		).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "Most guests" }));
		expect(
			screen.getByRole("option", { name: "Any number of guests" }),
		).toBeTruthy();
		fireEvent.keyDown(document, { key: "Escape" });

		const leave = screen.getByRole("button", { name: "When I leave" });
		expect(leave.textContent).toContain("End the party");
		fireEvent.click(leave);
		fireEvent.click(
			screen.getByRole("option", { name: "Keep it running" }),
		);
		await waitFor(() =>
			expect(mocked.updateParty).toHaveBeenCalledWith(7, {
				endWhenHostLeaves: false,
			}),
		);
	});
});

describe("the closing banner", () => {
	beforeEach(() => {
		vi.useFakeTimers();
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	it("counts down on the server clock and offers the host to add something", () => {
		const { room } = makeRoom("host");
		const onAddSomething = vi.fn();
		render(
			<PartyClosingBanner
				room={room}
				tone="overlay"
				onAddSomething={onAddSomething}
			/>,
		);
		expect(screen.queryByRole("status")).toBeNull();
		closing(room, "finished");
		expect(screen.getByRole("status").textContent).toContain(
			"Party ends in 10:00",
		);
		act(() => vi.advanceTimersByTime(61_000));
		expect(screen.getByRole("status").textContent).toContain(
			"Party ends in 8:59",
		);
		fireEvent.click(screen.getByRole("button", { name: /Add something/ }));
		expect(onAddSomething).toHaveBeenCalled();
		closing(room, null);
		expect(screen.queryByRole("status")).toBeNull();
	});

	it("asks everyone whether they are still watching", () => {
		const { room, sent } = makeRoom("guest");
		render(
			<PartyClosingBanner
				room={room}
				tone="overlay"
				onAddSomething={() => {}}
			/>,
		);
		closing(room, "idle");
		expect(screen.getByRole("status").textContent).toContain(
			"Still watching? Party ends in 10:00",
		);
		fireEvent.click(screen.getByRole("button", { name: "I'm here" }));
		expect(sent).toContainEqual({ type: "party_here", partyId: 7 });
	});

	it("shows members and guests of a video party only the countdown", () => {
		const member = makeRoom("member");
		const { unmount } = render(
			<PartyClosingBanner
				room={member.room}
				tone="overlay"
				onAddSomething={() => {}}
			/>,
		);
		closing(member.room, "finished");
		expect(screen.queryByRole("button")).toBeNull();
		unmount();

		const { room } = makeRoom("guest");
		render(
			<PartyClosingBanner
				room={room}
				tone="overlay"
				onAddSomething={() => {}}
			/>,
		);
		closing(room, "finished");
		expect(screen.getByRole("status").textContent).toContain(
			"Party ends in",
		);
		expect(screen.queryByRole("button")).toBeNull();
	});

	it("opens the queue from the party panel", async () => {
		const { room } = makeRoom("host");
		render(<PartyPanel room={room} onClose={() => {}} />);
		closing(room, "finished");
		fireEvent.click(screen.getByRole("button", { name: /Add something/ }));
		expect(
			screen
				.getByRole("tab", { name: /Queue/ })
				.getAttribute("aria-selected"),
		).toBe("true");
	});
});

describe("leaving as the host", () => {
	async function openAsHost(endWhenHostLeaves: boolean) {
		mocked.getParty.mockResolvedValue(
			snapshotFor("host", endWhenHostLeaves),
		);
		const onExit = vi.fn();
		render(<PartyPlayRoute partyId={7} onExit={onExit} />);
		await screen.findByTestId("player");
		act(() => players[players.length - 1].onExit());
		await screen.findByRole("dialog", { name: "Leave the watch party" });
		return onExit;
	}

	it("ends the party for everyone, the choice in focus", async () => {
		const onExit = await openAsHost(true);
		const end = screen.getByRole("button", { name: "End the party" });
		await waitFor(() => expect(document.activeElement).toBe(end));
		fireEvent.click(end);
		await waitFor(() => expect(onExit).toHaveBeenCalled());
		expect(mocked.endParty).toHaveBeenCalledWith(7);
		expect(mocked.updateParty).not.toHaveBeenCalled();
		expect(mocked.leaveParty).not.toHaveBeenCalled();
	});

	it("leaves the party running and turns off ending on leave", async () => {
		const onExit = await openAsHost(true);
		fireEvent.click(
			screen.getByRole("button", { name: "Leave it running" }),
		);
		await waitFor(() => expect(onExit).toHaveBeenCalled());
		expect(mocked.updateParty).toHaveBeenCalledWith(7, {
			endWhenHostLeaves: false,
		});
		expect(mocked.endParty).not.toHaveBeenCalled();
	});

	it("focuses Leave it running when the party keeps running anyway", async () => {
		const onExit = await openAsHost(false);
		const keep = screen.getByRole("button", { name: "Leave it running" });
		await waitFor(() => expect(document.activeElement).toBe(keep));
		fireEvent.click(keep);
		await waitFor(() => expect(onExit).toHaveBeenCalled());
		expect(mocked.updateParty).not.toHaveBeenCalled();
	});

	it("stays in the party", async () => {
		const onExit = await openAsHost(true);
		fireEvent.click(screen.getByRole("button", { name: "Stay" }));
		expect(
			screen.queryByRole("dialog", { name: "Leave the watch party" }),
		).toBeNull();
		expect(onExit).not.toHaveBeenCalled();
	});

	it("lets members leave without asking", async () => {
		mocked.getParty.mockResolvedValue(snapshotFor("member"));
		const onExit = vi.fn();
		render(<PartyPlayRoute partyId={7} onExit={onExit} />);
		await screen.findByTestId("player");
		act(() => players[players.length - 1].onExit());
		expect(onExit).toHaveBeenCalled();
		expect(mocked.leaveParty).toHaveBeenCalledWith(7);
		expect(screen.queryByRole("dialog")).toBeNull();
	});
});
