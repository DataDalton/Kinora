import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PartySnapshot } from "@/lib/party/api";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";
import type { RealtimeMessage } from "@/lib/realtime";

class FakeMedia extends EventTarget {
	paused = true;
	ended = false;
	seeking = false;
	readyState = 4;
	duration = 3600;
	autoplay = true;
	private time = 0;
	private rate = 1;

	get currentTime() {
		return this.time;
	}
	set currentTime(value: number) {
		this.time = value;
		this.dispatchEvent(new Event("seeked"));
	}
	get playbackRate() {
		return this.rate;
	}
	set playbackRate(value: number) {
		this.rate = value;
		this.dispatchEvent(new Event("ratechange"));
	}
	play() {
		this.paused = false;
		this.dispatchEvent(new Event("play"));
		return Promise.resolve();
	}
	pause() {
		this.paused = true;
		this.dispatchEvent(new Event("pause"));
	}
	// Moves the picture forward without events, like playback does.
	advance(seconds: number) {
		if (!this.paused) this.time += seconds * this.rate;
	}
}

class FakeTransport implements PartyTransport {
	sent: Array<Record<string, unknown>> = [];
	handlers = new Set<(message: RealtimeMessage) => void>();
	send(message: object) {
		this.sent.push(message as Record<string, unknown>);
		return true;
	}
	subscribe(handler: (message: RealtimeMessage) => void) {
		this.handlers.add(handler);
		return () => this.handlers.delete(handler);
	}
	onOpen() {
		return () => {};
	}
	isOpen() {
		return true;
	}
	deliver(message: RealtimeMessage) {
		this.handlers.forEach((handler) => handler(message));
	}
	states() {
		return this.sent.filter((message) => message.type === "party_state");
	}
}

function snapshot(
	kind: "host" | "member" | "guest",
	canControl: boolean,
	serverTime: number,
): PartySnapshot {
	return {
		party: {
			id: 7,
			title: "Heat",
			mediaType: "movie",
			mediaId: 5,
			hostName: "host",
			guestControl: canControl,
			quality: null,
			active: true,
		},
		me: {
			memberId: kind === "host" ? 1 : 2,
			kind,
			name: kind,
			canControl,
			isHost: kind === "host",
		},
		state: {
			paused: true,
			position: 100,
			rate: 1,
			at: serverTime,
			seq: 1,
			by: 1,
		},
		serverTime,
		members: [],
		chat: [],
	};
}

let localMs = 0;
const now = () => localMs;

function setup(kind: "host" | "member" | "guest", canControl = true) {
	const transport = new FakeTransport();
	// The local clock runs 250 seconds behind the server.
	localMs = 1_000_000;
	const room = new PartyRoom(
		snapshot(kind, canControl, localMs / 1000 + 250),
		transport,
		{ now },
	);
	const media = new FakeMedia();
	room.start();
	room.attach(media as unknown as HTMLMediaElement);
	return { room, media, transport };
}

function sync(
	transport: FakeTransport,
	state: Partial<{ paused: boolean; position: number; rate: number }>,
	seq: number,
	by = 1,
) {
	transport.deliver({
		type: "party_sync",
		partyId: 7,
		state: {
			paused: false,
			position: 100,
			rate: 1,
			at: localMs / 1000 + 250,
			seq,
			by,
			...state,
		},
	});
}

describe("PartyRoom", () => {
	beforeEach(() => {
		vi.useFakeTimers();
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	it("turns autoplay off and starts the follower at the party position", () => {
		const { media, transport } = setup("member");
		expect(media.autoplay).toBe(false);
		expect(media.currentTime).toBe(100);
		sync(transport, { paused: false, position: 200 }, 2);
		expect(media.paused).toBe(false);
		expect(media.currentTime).toBe(200);
		expect(transport.states()).toEqual([]);
	});

	it("corrects a small drift by rate and sends nothing back", () => {
		const { media, transport } = setup("member");
		sync(transport, { paused: false, position: 100 }, 2);
		media.currentTime = 100.4;
		vi.advanceTimersByTime(500);
		expect(media.playbackRate).toBeLessThan(1);
		expect(media.playbackRate).toBeGreaterThanOrEqual(0.95);
		expect(transport.states()).toEqual([]);
	});

	it("sends the viewer's own pause and seek to the party", () => {
		const { room, media, transport } = setup("member");
		sync(transport, { paused: false }, 2);
		room.noteUserInput();
		media.pause();
		expect(transport.states().at(-1)).toMatchObject({
			paused: true,
			reason: "pause",
		});
		room.noteUserInput();
		media.currentTime = 42;
		expect(transport.states().at(-1)).toMatchObject({
			position: 42,
			reason: "seek",
		});
	});

	it("ignores media events without a click or key press", () => {
		const { room, media, transport } = setup("member");
		media.currentTime = 30;
		expect(transport.states()).toEqual([]);
		expect(media.currentTime).toBe(100);
		media.play();
		expect(transport.states()).toEqual([]);
		expect(media.paused).toBe(true);
		localMs += 10_000;
		room.noteUserInput();
		localMs += 3000;
		media.play();
		expect(transport.states()).toEqual([]);
	});

	it("takes play and pause in the picture in picture window as the viewer's own", () => {
		const { media, transport } = setup("member");
		sync(transport, { paused: false }, 2);
		vi.stubGlobal("document", {
			pictureInPictureElement: media,
			addEventListener: () => {},
			removeEventListener: () => {},
		});
		media.pause();
		vi.unstubAllGlobals();
		expect(transport.states().at(-1)).toMatchObject({
			paused: true,
			reason: "pause",
		});
		expect(media.paused).toBe(true);
	});

	it("keeps a watch-only guest with the party", () => {
		const { room, media, transport } = setup("guest", false);
		sync(transport, { paused: false }, 2);
		room.noteUserInput();
		media.pause();
		expect(transport.states()).toEqual([]);
		expect(media.paused).toBe(false);
		expect(room.getView().notice).toBe("The host keeps the controls.");
	});

	it("lets the host follow a change by someone else and send heartbeats", () => {
		const { media, transport } = setup("host");
		sync(transport, { paused: false, position: 500 }, 2, 2);
		expect(media.paused).toBe(false);
		expect(media.currentTime).toBe(500);
		media.advance(5);
		vi.advanceTimersByTime(5000);
		expect(transport.states().at(-1)).toMatchObject({
			reason: "heartbeat",
			position: 505,
			paused: false,
		});
	});

	it("drops older states and learns the clock from answers", () => {
		const { room, transport } = setup("member");
		sync(transport, { position: 300 }, 5);
		sync(transport, { position: 10 }, 4);
		expect(room.getView().state.position).toBe(300);
		transport.deliver({
			type: "party_clock",
			clientTime: localMs / 1000,
			serverTime: localMs / 1000 + 250.5,
		});
		expect(room.clock.offset()).toBeCloseTo(250.5, 3);
	});

	it("stops following once removed", () => {
		const { room, media, transport } = setup("guest", true);
		sync(transport, { paused: false }, 2);
		transport.deliver({
			type: "party_removed",
			partyId: 7,
			reason: "The host removed you from this watch party.",
		});
		expect(media.paused).toBe(true);
		expect(room.getView().ended).toContain("removed");
		expect(room.sendChat("hello")).toBe(false);
	});

	it("ignores messages of another party", () => {
		const { room, transport } = setup("member");
		transport.deliver({
			type: "party_chat",
			partyId: 8,
			message: { id: 1, memberId: 3, author: "x", text: "hi" },
		});
		expect(room.getView().chat).toEqual([]);
	});

	it("keeps the countdown to the party's end until the server withdraws it", () => {
		const { room, transport } = setup("member");
		expect(room.getView().closing).toBeNull();
		const endsAt = localMs / 1000 + 250 + 600;
		transport.deliver({
			type: "party_closing",
			partyId: 7,
			closing: { reason: "idle", endsAt },
			serverTime: localMs / 1000 + 250,
		});
		expect(room.getView().closing).toEqual({ reason: "idle", endsAt });
		expect(room.serverNow()).toBeCloseTo(localMs / 1000 + 250, 3);
		expect(room.sendHere()).toBe(true);
		expect(transport.sent.at(-1)).toEqual({
			type: "party_here",
			partyId: 7,
		});
		transport.deliver({
			type: "party_closing",
			partyId: 7,
			closing: null,
			serverTime: localMs / 1000 + 250,
		});
		expect(room.getView().closing).toBeNull();
	});

	it("reports the end of the party's item from anyone who may steer", () => {
		const transport = new FakeTransport();
		const member = snapshot("member", true, 0);
		member.party = { ...member.party, mediaId: 3 } as typeof member.party;
		const room = new PartyRoom(member, transport, { now });
		expect(room.reportFinished()).toBe(true);
		expect(transport.sent.at(-1)).toEqual({
			type: "party_finished",
			partyId: 7,
			mediaType: "movie",
			mediaId: 3,
		});
		expect(room.reportedFinished("movie:3")).toBe(true);
		expect(room.reportedFinished("movie:4")).toBe(false);

		const watcher = new PartyRoom(
			{ ...member, me: { ...member.me, canControl: false } },
			new FakeTransport(),
			{ now },
		);
		expect(watcher.reportFinished()).toBe(false);
		// A guest allowed to steer names the item from the guest view.
		const guestTransport = new FakeTransport();
		const guest = new PartyRoom(
			snapshot("guest", true, 0),
			guestTransport,
			{
				now,
			},
		);
		expect(guest.reportFinished()).toBe(true);
		expect(guestTransport.sent.at(-1)).toMatchObject({
			type: "party_finished",
			mediaId: 5,
		});
	});
});
