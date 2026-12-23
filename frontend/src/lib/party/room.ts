// One watch party as a player takes part in it. A PartyRoom keeps the party's state, members,
// chat and flags from the socket, keeps a media element in step with the party, and turns the
// viewer's own play, pause, seek and speed changes into party changes when they may steer.
//
// The host's player is the clock. It follows changes others make, and sends its position as a
// heartbeat every HOST_HEARTBEAT_MS and whenever playback starts again after buffering. Every
// other player follows the party state with the corrections of lib/party/sync, checked every
// SYNC_TICK_MS. Changes the room makes to the media itself are marked, so their media events
// are not sent back to the party as the viewer's own. A media event counts as the viewer's
// only within USER_INPUT_WINDOW_MS of a click, tap or key press, so the player's own start
// position seek or a stream reload never steers the party. Media keys, headsets and commands
// from other devices call noteUserInput, and play and pause in the browser's picture in picture
// window, which has no input events of its own, always count. The element's autoplay is turned
// off while attached, since the room decides when it plays.
//
// The host moves the party from item to item. party_moved names the new item with its state,
// which the room takes whatever its sequence number, and the page swaps its player for one of
// the new item, read from the view's party.
//
// Players that may steer report the end of the party's item with party_finished, and the
// server moves the party on or starts the countdown to its end. The countdown, and the
// question whether anyone is still watching, arrive as party_closing and show in the view's
// closing until the server withdraws them.

import type { RealtimeMessage } from "@/lib/realtime";
import type {
	GuestPartyView,
	PartyChatMessage,
	PartyClosing,
	PartyMe,
	PartyMember,
	PartyRules,
	PartySnapshot,
	PartySummary,
	PartyView,
	ReactionKind,
} from "./api";
import {
	correctionFor,
	expectedPosition,
	SEEK_THRESHOLD_SECONDS,
	ServerClock,
	type PartyState,
} from "./sync";

export interface PartyTransport {
	send(message: object): boolean;
	subscribe(handler: (message: RealtimeMessage) => void): () => void;
	onOpen(handler: () => void): () => void;
	isOpen(): boolean;
}

export interface PartyReaction {
	kind: ReactionKind;
	position: number;
	by: string | null;
}

export interface PartyRoomView {
	party: PartyView | GuestPartyView;
	me: PartyMe;
	state: PartyState;
	members: PartyMember[];
	chat: PartyChatMessage[];
	// Set once the party ended or this viewer was removed, with the reason to show.
	ended: string | null;
	// The last refusal from the server, such as a change by a viewer who may not steer.
	notice: string | null;
	// The countdown to the party's end, or null while none runs.
	closing: PartyClosing | null;
}

export const HOST_HEARTBEAT_MS = 5000;
export const SYNC_TICK_MS = 500;
export const PRESENCE_PING_MS = 15000;
export const CLOCK_REFRESH_MS = 30000;
// Quick round trips sent when the socket opens, for a good first clock estimate.
const CLOCK_BURST = 5;
const CLOCK_BURST_GAP_MS = 250;
// How long a media event the room caused is expected.
const OWN_EVENT_MS = 4000;
const CHAT_KEEP = 200;
export const USER_INPUT_WINDOW_MS = 2000;
const NOTICE_MS = 4000;

type MediaEventName = "play" | "pause" | "seeked" | "ratechange";

export interface PartyRoomOptions {
	// Milliseconds on the local clock. Tests pass a simulated clock.
	now?: () => number;
}

export class PartyRoom {
	readonly partyId: number;
	readonly clock = new ServerClock();
	private view: PartyRoomView;
	private transport: PartyTransport;
	private now: () => number;
	private listeners = new Set<() => void>();
	private reactionListeners = new Set<(reaction: PartyReaction) => void>();
	private cleanups: Array<() => void> = [];
	private media: HTMLMediaElement | null = null;
	private ownEvents: Record<MediaEventName, number> = {
		play: 0,
		pause: 0,
		seeked: 0,
		ratechange: 0,
	};
	private noticeTimer: ReturnType<typeof setTimeout> | null = null;
	private started = false;
	private lastInputAt = Number.NEGATIVE_INFINITY;
	// The item this player last reported as finished, as "mediaType:mediaId".
	private finishedItem: string | null = null;
	// The height this viewer picked in the quality menu, kept across the party's items.
	// Undefined until the viewer picks, null for the original picture.
	qualityPick: number | null | undefined = undefined;

	constructor(
		snapshot: PartySnapshot,
		transport: PartyTransport,
		options: PartyRoomOptions = {},
	) {
		this.partyId = snapshot.party.id;
		this.transport = transport;
		this.now = options.now ?? (() => Date.now());
		this.clock.seed(snapshot.serverTime, this.now() / 1000);
		this.view = {
			party: snapshot.party,
			me: snapshot.me,
			state: snapshot.state,
			members: snapshot.members,
			chat: snapshot.chat,
			ended: null,
			notice: null,
			closing: snapshot.closing ?? null,
		};
	}

	// useSyncExternalStore reads these two.
	getView = (): PartyRoomView => this.view;

	subscribe = (listener: () => void): (() => void) => {
		this.listeners.add(listener);
		return () => {
			this.listeners.delete(listener);
		};
	};

	onReaction(listener: (reaction: PartyReaction) => void): () => void {
		this.reactionListeners.add(listener);
		return () => {
			this.reactionListeners.delete(listener);
		};
	}

	// Every socket message of this party, such as the song queue of a music party.
	onMessage(listener: (message: RealtimeMessage) => void): () => void {
		return this.transport.subscribe((message) => {
			if (message.partyId === this.partyId) listener(message);
		});
	}

	get isHost(): boolean {
		return this.view.me.isHost;
	}

	get canControl(): boolean {
		return this.view.me.canControl && this.view.ended === null;
	}

	// Epoch seconds on the server clock.
	serverNow(): number {
		return this.clock.serverNow(this.now() / 1000);
	}

	// The party's position now, for a player that is about to start.
	currentPosition(): number {
		return expectedPosition(
			this.view.state,
			this.clock.serverNow(this.now() / 1000),
		);
	}

	start(): void {
		if (this.started) return;
		this.started = true;
		this.cleanups.push(
			this.transport.subscribe((message) => this.receive(message)),
		);
		this.cleanups.push(this.transport.onOpen(() => this.greet()));
		if (this.transport.isOpen()) this.greet();
		const every = (ms: number, run: () => void) => {
			const timer = setInterval(run, ms);
			this.cleanups.push(() => clearInterval(timer));
		};
		every(SYNC_TICK_MS, () => this.tick());
		every(PRESENCE_PING_MS, () =>
			this.send({ type: "party_ping", partyId: this.partyId }),
		);
		every(CLOCK_REFRESH_MS, () => this.measureClock());
		every(HOST_HEARTBEAT_MS, () => this.heartbeat());
		if (typeof document !== "undefined") {
			const noteInput = () => this.noteUserInput();
			for (const name of ["pointerdown", "pointerup", "keydown"]) {
				document.addEventListener(name, noteInput, true);
				this.cleanups.push(() =>
					document.removeEventListener(name, noteInput, true),
				);
			}
		}
	}

	// Marks that the viewer just clicked, tapped or pressed a key, or used a control outside the
	// page such as a media key.
	noteUserInput(): void {
		this.lastInputAt = this.now();
	}

	stop(): void {
		this.cleanups.forEach((cleanup) => cleanup());
		this.cleanups = [];
		this.detach();
		if (this.noticeTimer) clearTimeout(this.noticeTimer);
		this.started = false;
	}

	sendChat(text: string): boolean {
		const trimmed = text.trim();
		if (!trimmed || this.view.ended) return false;
		return this.send({
			type: "party_chat",
			partyId: this.partyId,
			text: trimmed,
		});
	}

	sendReaction(kind: ReactionKind): boolean {
		if (this.view.ended) return false;
		const position = this.media?.currentTime ?? this.currentPosition();
		return this.send({
			type: "party_reaction",
			partyId: this.partyId,
			kind,
			position: Number.isFinite(position) ? position : 0,
		});
	}

	// Answers the question whether anyone is still watching.
	sendHere(): boolean {
		if (this.view.ended) return false;
		return this.send({ type: "party_here", partyId: this.partyId });
	}

	// Tells the server this player reached the end of the party's item. Only players that may
	// steer report it, and only members, since the guest view does not name the item.
	reportFinished(): boolean {
		if (!this.canControl) return false;
		const party = this.view.party;
		this.finishedItem = `${party.mediaType}:${party.mediaId}`;
		return this.send({
			type: "party_finished",
			partyId: this.partyId,
			mediaType: party.mediaType,
			mediaId: party.mediaId,
		});
	}

	// Whether this player already reported the item as finished, so a next item countdown
	// that runs out afterwards does not move the party a second time.
	reportedFinished(itemKey: string): boolean {
		return this.finishedItem === itemKey;
	}

	// Keeps the media element in step with the party until the returned function runs.
	attach(media: HTMLMediaElement): () => void {
		this.detach();
		this.media = media;
		const autoplay = media.autoplay;
		media.autoplay = false;
		const handlers: Array<[string, () => void]> = [
			["play", () => this.localEvent("play")],
			["pause", () => this.localEvent("pause")],
			["seeked", () => this.localEvent("seeked")],
			["ratechange", () => this.localEvent("ratechange")],
			["playing", () => this.heartbeat()],
			["loadedmetadata", () => this.applyState(true)],
		];
		for (const [name, handler] of handlers) {
			media.addEventListener(name, handler);
		}
		this.detachMedia = () => {
			for (const [name, handler] of handlers) {
				media.removeEventListener(name, handler);
			}
			media.autoplay = autoplay;
		};
		this.applyState(true);
		return () => {
			if (this.media === media) this.detach();
		};
	}

	private detachMedia: (() => void) | null = null;

	private detach(): void {
		this.detachMedia?.();
		this.detachMedia = null;
		this.media = null;
	}

	private send(message: object): boolean {
		return this.transport.send(message);
	}

	private greet(): void {
		this.send({ type: "party_hello", partyId: this.partyId });
		for (let index = 0; index < CLOCK_BURST; index++) {
			const timer = setTimeout(
				() => this.measureClock(),
				index * CLOCK_BURST_GAP_MS,
			);
			this.cleanups.push(() => clearTimeout(timer));
		}
	}

	private measureClock(): void {
		this.send({ type: "party_clock", clientTime: this.now() / 1000 });
	}

	private update(changes: Partial<PartyRoomView>): void {
		this.view = { ...this.view, ...changes };
		this.listeners.forEach((listener) => listener());
	}

	private showNotice(notice: string): void {
		this.update({ notice });
		if (this.noticeTimer) clearTimeout(this.noticeTimer);
		this.noticeTimer = setTimeout(
			() => this.update({ notice: null }),
			NOTICE_MS,
		);
	}

	// Handles one socket message. Public for tests.
	receive(message: RealtimeMessage): void {
		if (message.type === "party_clock") {
			const sentAt = Number(message.clientTime);
			const serverTime = Number(message.serverTime);
			if (Number.isFinite(sentAt) && Number.isFinite(serverTime)) {
				this.clock.addSample(sentAt, serverTime, this.now() / 1000);
			}
			return;
		}
		if (message.partyId !== this.partyId) return;
		switch (message.type) {
			case "party_snapshot": {
				const snapshot = message as unknown as PartySnapshot;
				this.update({
					party: snapshot.party,
					me: snapshot.me,
					members: snapshot.members,
					chat: snapshot.chat,
					...(snapshot.closing !== undefined
						? { closing: snapshot.closing }
						: {}),
				});
				this.takeState(snapshot.state);
				break;
			}
			case "party_sync":
				this.takeState(message.state as PartyState);
				break;
			case "party_members":
				this.update({ members: message.members as PartyMember[] });
				break;
			case "party_updated": {
				const party = message.party as PartySummary | GuestPartyView;
				const rules = message.rules as PartyRules | undefined;
				const merged = {
					...this.view.party,
					...party,
					...(rules ? { rules } : {}),
				} as PartyView;
				const me =
					this.view.me.kind === "guest"
						? { ...this.view.me, canControl: party.guestControl }
						: this.view.me;
				this.update({ party: merged, me });
				break;
			}
			case "party_moved": {
				// The party plays another item. The player of the old item lets go of its media,
				// and the player of the new one attaches and follows the new state.
				const party = message.party as PartySummary | GuestPartyView;
				const rules = message.rules as PartyRules | undefined;
				const serverTime = Number(message.serverTime);
				if (Number.isFinite(serverTime) && !this.clock.hasSamples())
					this.clock.seed(serverTime, this.now() / 1000);
				this.detach();
				this.update({
					party: {
						...this.view.party,
						...party,
						...(rules ? { rules } : {}),
					} as PartyView,
					state: message.state as PartyState,
				});
				break;
			}
			case "party_closing": {
				const serverTime = Number(message.serverTime);
				if (Number.isFinite(serverTime) && !this.clock.hasSamples())
					this.clock.seed(serverTime, this.now() / 1000);
				const closing = message.closing as PartyClosing | null;
				this.update({
					closing:
						closing && Number.isFinite(Number(closing.endsAt))
							? closing
							: null,
				});
				break;
			}
			case "party_chat": {
				const chat = [
					...this.view.chat,
					message.message as PartyChatMessage,
				].slice(-CHAT_KEEP);
				this.update({ chat });
				break;
			}
			case "party_reaction": {
				const reaction = message.reaction as PartyReaction;
				this.reactionListeners.forEach((listener) =>
					listener(reaction),
				);
				break;
			}
			case "party_refused":
				this.showNotice(
					typeof message.reason === "string"
						? message.reason
						: "The host keeps the controls.",
				);
				// The player went its own way, so it goes back to the party.
				this.applyState(true);
				break;
			case "party_ended":
			case "party_removed":
				this.update({
					ended:
						typeof message.reason === "string"
							? message.reason
							: "This watch party ended.",
					closing: null,
				});
				this.media?.pause();
				break;
		}
	}

	private takeState(state: PartyState): void {
		if (!state || state.seq < this.view.state.seq) return;
		const fromSelf = state.by === this.view.me.memberId;
		this.update({ state });
		if (!fromSelf) this.applyState(true);
	}

	private markOwn(event: MediaEventName): void {
		this.ownEvents[event] = this.now() + OWN_EVENT_MS;
	}

	private isOwn(event: MediaEventName): boolean {
		if (this.ownEvents[event] >= this.now()) {
			this.ownEvents[event] = 0;
			return true;
		}
		return false;
	}

	private seekMedia(media: HTMLMediaElement, position: number): void {
		const limit = Number.isFinite(media.duration)
			? Math.max(0, media.duration - 0.5)
			: position;
		this.markOwn("seeked");
		media.currentTime = Math.min(Math.max(0, position), limit);
	}

	// Brings play or pause in line with the party, and the position when the gap is large or
	// force is set. The host only follows changes made by others.
	private applyState(force: boolean): void {
		const media = this.media;
		if (!media || this.view.ended) return;
		const state = this.view.state;
		if (state.paused && !media.paused) {
			this.markOwn("pause");
			media.pause();
		} else if (!state.paused && media.paused && !media.ended) {
			this.markOwn("play");
			const result = media.play();
			if (result && typeof result.catch === "function") {
				result.catch(() =>
					this.showNotice("Press play to join the others."),
				);
			}
		}
		if (media.readyState < 1) return;
		const expected = this.currentPosition();
		const gap = Math.abs(media.currentTime - expected);
		if (this.isHost) {
			if (force && gap >= SEEK_THRESHOLD_SECONDS)
				this.seekMedia(media, expected);
			this.setRate(media, state.rate);
			return;
		}
		if (force && gap >= SEEK_THRESHOLD_SECONDS) {
			this.seekMedia(media, expected);
			this.setRate(media, state.rate);
			return;
		}
		this.tick();
	}

	private setRate(media: HTMLMediaElement, rate: number): void {
		if (Math.abs(media.playbackRate - rate) < 0.0005) return;
		this.markOwn("ratechange");
		media.playbackRate = rate;
	}

	// The follower's drift correction. Public for tests.
	tick(): void {
		const media = this.media;
		if (!media || this.isHost || this.view.ended) return;
		if (media.readyState < 2 || media.seeking) return;
		const correction = correctionFor(
			media.currentTime,
			this.currentPosition(),
			this.view.state,
		);
		if (correction.action === "seek") {
			this.seekMedia(media, correction.position);
		}
		this.setRate(media, correction.rate);
	}

	private heartbeat(): void {
		const media = this.media;
		if (!media || !this.isHost || this.view.ended) return;
		if (media.readyState < 1) return;
		this.sendState("heartbeat");
	}

	private sendState(
		reason: "play" | "pause" | "seek" | "rate" | "heartbeat",
	): void {
		const media = this.media;
		if (!media) return;
		if (reason !== "heartbeat") {
			// Followed at once, before the server's answer replaces it.
			this.update({
				state: {
					...this.view.state,
					paused: media.paused,
					position: media.currentTime,
					at: this.clock.serverNow(this.now() / 1000),
					by: this.view.me.memberId,
				},
			});
		}
		this.send({
			type: "party_state",
			partyId: this.partyId,
			paused: media.paused,
			position: media.currentTime,
			rate: this.isHost ? media.playbackRate : this.view.state.rate,
			reason,
		});
	}

	private localEvent(event: MediaEventName): void {
		const media = this.media;
		if (!media || this.view.ended) return;
		if (this.isOwn(event)) return;
		const inPictureInPicture =
			(event === "play" || event === "pause") &&
			typeof document !== "undefined" &&
			document.pictureInPictureElement === media;
		if (
			!inPictureInPicture &&
			this.now() - this.lastInputAt > USER_INPUT_WINDOW_MS
		) {
			// Not the viewer's doing, so the player goes back to the party.
			if (event !== "ratechange") this.applyState(true);
			return;
		}
		if (event === "ratechange") {
			// Followers change their own rate to catch up. Only the host's speed is the party's.
			if (this.isHost) this.sendState("rate");
			return;
		}
		if (event === "pause" && media.ended) return;
		if (!this.canControl) {
			this.showNotice("The host keeps the controls.");
			this.applyState(true);
			return;
		}
		this.sendState(event === "seeked" ? "seek" : event);
	}
}
