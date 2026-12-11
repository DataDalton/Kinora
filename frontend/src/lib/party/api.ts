import axios from "axios";
import api from "@/lib/api";
import type { PlaybackMediaType, PlaybackSession } from "@/lib/api/playback";
import type { DeviceCapabilities } from "@/lib/playback/capabilities";
import type { PartyState } from "./sync";

export type ReactionKind = "heart" | "laugh" | "wow" | "sad" | "fire" | "clap";
// The quality the host plays, which everyone else plays at most. Null is the file's own.
export type PartyQuality = "480" | "720" | "1080" | "1440" | "2160";

export interface PartySummary {
	id: number;
	title: string;
	mediaType: PlaybackMediaType;
	mediaId: number;
	hostName: string;
	hostUserId: number;
	locked: boolean;
	hasPin: boolean;
	guestControl: boolean;
	quality: PartyQuality | null;
	createdAt: string | null;
	active: boolean;
}

export interface PartyRules {
	allowGuests: boolean;
	guestControl: boolean;
	quality: PartyQuality | null;
	// Null when the party takes any number of guests.
	maxGuests: number | null;
	locked: boolean;
	hasPin: boolean;
	// Whether the server ends the party once the host's player has been gone a short while.
	endWhenHostLeaves: boolean;
}

// The party as a member sees it. Guests get the fields of GuestPartyView only.
export interface PartyView extends PartySummary {
	rules?: PartyRules;
	inviteUrl?: string;
}

export interface GuestPartyView {
	id: number;
	title: string;
	mediaType: PlaybackMediaType;
	mediaId: number;
	hostName: string;
	guestControl: boolean;
	quality: PartyQuality | null;
	active: boolean;
}

export interface PartyMember {
	id: number;
	kind: "host" | "member" | "guest";
	name: string;
	joined: boolean;
	watching: boolean;
}

export interface PartyChatMessage {
	id: number;
	memberId: number;
	author: string | null;
	authorKind: string | null;
	text: string;
	at: string | null;
}

export interface PartyMe {
	memberId: number;
	kind: "host" | "member" | "guest";
	name: string;
	canControl: boolean;
	isHost: boolean;
}

// The countdown to the party's end. A finished party ran out of items, an idle one asks
// whether anyone is still watching. endsAt is in epoch seconds on the server clock.
export interface PartyClosing {
	reason: "finished" | "idle";
	endsAt: number;
}

export interface PartySnapshot {
	party: PartyView | GuestPartyView;
	me: PartyMe;
	state: PartyState;
	serverTime: number;
	members: PartyMember[];
	chat: PartyChatMessage[];
	// Absent from older servers.
	closing?: PartyClosing | null;
}

export interface PartyListEntry extends PartySummary {
	joined: boolean;
	invited: boolean;
	isHost: boolean;
	watching: number;
}

export interface PartyCreateOptions {
	mediaType: PlaybackMediaType;
	mediaId: number;
	allowGuests: boolean;
	guestControl: boolean;
	// The quality the host's player plays. Null is the file's own.
	quality: PartyQuality | null;
	endWhenHostLeaves: boolean;
	pin: string | null;
	position: number;
	// Items to play after this one, in order.
	queue?: PartyItemRef[];
	// Episodes after this one to queue, the rest of its season or of the show.
	queueEpisodes?: EpisodeScope | null;
	// How many following episodes to queue, at most.
	queueCount?: number | null;
}

export interface PartyItemRef {
	mediaType: PlaybackMediaType;
	mediaId: number;
}

export type EpisodeScope = "season" | "series";

// An item in the party queue or the one that plays next, with what a list shows of it.
export interface PartyItemCard extends PartyItemRef {
	title: string;
	subtitle?: string | null;
	imageUrl?: string | null;
}

export interface PartyUpdate {
	allowGuests?: boolean;
	guestControl?: boolean;
	quality?: PartyQuality | null;
	maxGuests?: number | null;
	locked?: boolean;
	pin?: string | null;
	endWhenHostLeaves?: boolean;
}

export interface InviteLink {
	inviteUrl: string;
	qrCode: string | null;
}

export interface PartyJoinEntry {
	id: number;
	kind: string;
	name: string | null;
	address: string | null;
	outcome: string;
	at: string;
}

export interface InvitableUser {
	id: number;
	username: string;
	joined: boolean;
	invited: boolean;
}

export const PARTIES_QUERY_KEY = "watch-parties";

export async function listParties(): Promise<{
	parties: PartyListEntry[];
	canHost: boolean;
}> {
	return (await api.get("/parties")).data;
}

export async function createParty(
	options: PartyCreateOptions,
): Promise<PartySnapshot> {
	const { pin, ...rest } = options;
	return (
		await api.post("/parties", {
			...rest,
			...(pin ? { pin } : {}),
		})
	).data;
}

export async function joinParty(
	partyId: number,
	pin?: string,
): Promise<PartySnapshot> {
	return (await api.post(`/parties/${partyId}/join`, pin ? { pin } : {}))
		.data;
}

export async function getParty(
	partyId: number,
): Promise<PartySnapshot | { party: PartySummary; me: null }> {
	return (await api.get(`/parties/${partyId}`)).data;
}

export async function leaveParty(partyId: number): Promise<void> {
	await api.post(`/parties/${partyId}/leave`);
}

export async function endParty(partyId: number): Promise<void> {
	await api.post(`/parties/${partyId}/end`);
}

export async function updateParty(
	partyId: number,
	update: PartyUpdate,
): Promise<PartySnapshot> {
	return (await api.patch(`/parties/${partyId}`, update)).data;
}

export async function getInviteLink(partyId: number): Promise<InviteLink> {
	return (await api.get(`/parties/${partyId}/invite-link`)).data;
}

export async function replaceInviteLink(partyId: number): Promise<InviteLink> {
	return (await api.post(`/parties/${partyId}/invite-link`)).data;
}

export async function listInvitable(partyId: number): Promise<InvitableUser[]> {
	return (await api.get(`/parties/${partyId}/invitable`)).data.users;
}

export async function inviteUsers(
	partyId: number,
	userIds: number[],
): Promise<number[]> {
	return (await api.post(`/parties/${partyId}/invite`, { userIds })).data
		.invited;
}

export async function removePartyMember(
	partyId: number,
	memberId: number,
): Promise<void> {
	await api.post(`/parties/${partyId}/members/${memberId}/remove`);
}

export async function listJoins(partyId: number): Promise<PartyJoinEntry[]> {
	return (await api.get(`/parties/${partyId}/joins`)).data.joins;
}

export interface ItemReactions {
	reactions: Array<{ kind: ReactionKind; position: number }>;
	// Whether this account may start a party for the item.
	canHost: boolean;
	// Whether the active profile replays reactions from earlier parties. Absent from older servers.
	showReactions?: boolean;
}

export async function setReactionReplay(enabled: boolean): Promise<boolean> {
	return (await api.put("/parties/reaction-replay", { enabled })).data
		.showReactions;
}

// The party queue and moving the party. Members read the queue, the host changes it.

export interface PartyQueueView {
	partyId: number;
	nowPlaying: PartyQueueItem | null;
	queue: PartyQueueItem[];
	pending: PartyQueueItem[];
	pendingCount: number;
	approvalRequired: boolean;
	isHost: boolean;
	// What plays after the party's item, the first queued entry or the next episode.
	upNext: PartyItemCard | null;
}

export interface PartyQueueItem {
	id: number;
	status: "pending" | "queued" | "playing" | "played" | "rejected";
	position: number;
	memberId: number | null;
	addedBy: string | null;
	mediaType: PlaybackMediaType;
	mediaId: number;
	// Null when the item is gone or the host's profile may no longer see it.
	item: PartyItemCard | null;
}

export async function getPartyQueue(partyId: number): Promise<PartyQueueView> {
	return (await api.get(`/parties/${partyId}/queue`)).data;
}

export async function queueItems(
	partyId: number,
	items: PartyItemRef[],
): Promise<void> {
	await api.post(`/parties/${partyId}/queue`, { items });
}

export async function queueEpisodes(
	partyId: number,
	choice: { scope?: EpisodeScope | null; count?: number | null },
): Promise<void> {
	await api.post(`/parties/${partyId}/queue/episodes`, {
		...(choice.scope ? { scope: choice.scope } : {}),
		...(choice.count ? { count: choice.count } : {}),
	});
}

export async function removeQueued(
	partyId: number,
	itemId: number,
): Promise<void> {
	await api.delete(`/parties/${partyId}/queue/${itemId}`);
}

export async function clearPartyQueue(partyId: number): Promise<void> {
	await api.delete(`/parties/${partyId}/queue`);
}

export async function orderPartyQueue(
	partyId: number,
	itemIds: number[],
): Promise<void> {
	await api.put(`/parties/${partyId}/queue/order`, { itemIds });
}

// Moves the party to what plays next. nowPlaying is null when nothing follows.
export async function playNextInParty(
	partyId: number,
): Promise<PartySnapshot & { nowPlaying: PartyQueueItem | null }> {
	return (await api.post(`/parties/${partyId}/next`)).data;
}

export async function moveParty(
	partyId: number,
	item: PartyItemRef,
): Promise<PartySnapshot> {
	return (await api.post(`/parties/${partyId}/move`, item)).data;
}

export async function playQueued(
	partyId: number,
	itemId: number,
): Promise<PartySnapshot> {
	return (await api.post(`/parties/${partyId}/queue/${itemId}/play`)).data;
}

export async function storedReactions(
	mediaType: PlaybackMediaType,
	mediaId: number,
): Promise<ItemReactions> {
	return (await api.get(`/parties/reactions/${mediaType}/${mediaId}`)).data;
}

// Guest calls go through their own client. It sends no account token and has no sign-in
// redirect, so a guest page never touches the account routes.
const API_URL =
	process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";
const guestClient = axios.create({ baseURL: API_URL });

guestClient.interceptors.response.use(
	(response) => response,
	(error) => {
		const detail = error.response?.data?.detail;
		if (typeof detail === "string") error.message = detail;
		return Promise.reject(error);
	},
);

export const GUEST_HEADER = "X-Party-Guest";

export interface GuestInvitePreview {
	party: GuestPartyView;
	needsPin: boolean;
	locked: boolean;
	guestsAllowed: boolean;
	full: boolean;
	ended: boolean;
	endedReason: string | null;
}

export async function previewInvite(
	invite: string,
): Promise<GuestInvitePreview> {
	return (
		await guestClient.get(
			`/parties/guest/invite/${encodeURIComponent(invite)}`,
		)
	).data;
}

export async function joinAsGuest(
	invite: string,
	name: string,
	pin?: string,
): Promise<PartySnapshot & { guestToken: string }> {
	return (
		await guestClient.post("/parties/guest/join", {
			invite,
			name,
			...(pin ? { pin } : {}),
		})
	).data;
}

export async function guestSnapshot(token: string): Promise<PartySnapshot> {
	return (
		await guestClient.get("/parties/guest/me", {
			headers: { [GUEST_HEADER]: token },
		})
	).data;
}

export async function guestLeave(token: string): Promise<void> {
	await guestClient.post("/parties/guest/leave", null, {
		headers: { [GUEST_HEADER]: token },
	});
}

export interface GuestSessionRequest {
	startPosition?: number;
	// The tallest picture the guest wants, at most the party's quality.
	maxHeight?: number;
	audioStreamIndex?: number;
	subtitleStreamIndex?: number | null;
	capabilities: DeviceCapabilities;
}

export async function createGuestSession(
	token: string,
	request: GuestSessionRequest,
): Promise<PlaybackSession> {
	return (
		await guestClient.post("/parties/guest/sessions", request, {
			headers: { [GUEST_HEADER]: token },
		})
	).data;
}

function guestSessionUrl(
	playSessionId: string,
	action: "progress" | "stop",
	streamToken: string,
): string {
	return `${API_URL.replace(/\/$/, "")}/parties/guest/sessions/${playSessionId}/${action}?t=${encodeURIComponent(streamToken)}`;
}

// Progress of a guest session. Answers a stop reason once the guest is no longer allowed in.
export async function reportGuestProgress(
	playSessionId: string,
	streamToken: string,
	report: { position: number; paused: boolean; ended?: boolean },
): Promise<string | null> {
	const response = await guestClient.post(
		guestSessionUrl(playSessionId, "progress", streamToken),
		JSON.stringify(report),
		{ headers: { "Content-Type": "text/plain" } },
	);
	const answer = response?.data as
		| { stop?: boolean; reason?: string }
		| undefined;
	return answer?.stop ? (answer.reason ?? "The watch party is over.") : null;
}

// Ends a guest session, also while the page closes.
export function stopGuestSession(
	playSessionId: string,
	streamToken: string,
	position: number,
): void {
	const url = guestSessionUrl(playSessionId, "stop", streamToken);
	const payload = JSON.stringify({ position });
	try {
		if (typeof navigator !== "undefined" && navigator.sendBeacon) {
			if (
				navigator.sendBeacon(
					url,
					new Blob([payload], { type: "text/plain" }),
				)
			)
				return;
		}
	} catch {
		// Falls through to fetch.
	}
	void fetch(url, {
		method: "POST",
		body: payload,
		headers: { "Content-Type": "text/plain" },
		keepalive: true,
	}).catch(() => {});
}

// The realtime address of guests. RealtimeClient appends /stream and the token.
export function guestSocketBase(): string {
	const configured = process.env.NEXT_PUBLIC_WS_URL;
	if (configured)
		return configured.replace(/\/$/, "").replace(/\/ws$/, "/parties/guest");
	const protocol = window.location.protocol === "https:" ? "wss" : "ws";
	return `${protocol}://${window.location.host}/api/v1/parties/guest`;
}
