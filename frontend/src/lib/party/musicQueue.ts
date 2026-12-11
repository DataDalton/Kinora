import axios from "axios";
import api from "../api";
import { GUEST_HEADER } from "./api";

// The song queue of a music party. Members call the party routes with their account, guests
// the guest routes with their party token. The host approves, orders and advances the queue.

export interface PartyQueueTrack {
	id: number;
	title: string;
	artistName: string | null;
	albumTitle: string | null;
	albumId: number | null;
	coverUrl: string | null;
	durationSeconds: number | null;
	explicit: boolean;
}

export interface PartyQueueEntry {
	id: number;
	status: "pending" | "queued" | "playing" | "played" | "rejected";
	position: number;
	memberId: number | null;
	addedBy: string | null;
	addedAt: string | null;
	track: PartyQueueTrack | null;
}

export interface PartyQueue {
	partyId: number;
	approvalRequired: boolean;
	nowPlaying: PartyQueueEntry | null;
	queue: PartyQueueEntry[];
	// The host sees every song waiting for approval, others only their own.
	pending: PartyQueueEntry[];
	pendingCount: number;
	isHost?: boolean;
}

// Sends the calls of one viewer, a member by party id or a guest by token.
export interface PartyQueueClient {
	load(): Promise<PartyQueue>;
	search(query: string): Promise<PartyQueueTrack[]>;
	add(trackIds: number[]): Promise<void>;
	remove(itemId: number): Promise<void>;
}

const API_URL =
	process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";
const guestClient = axios.create({ baseURL: API_URL });

export function memberQueueClient(partyId: number): PartyQueueClient {
	const base = `/music/party/${partyId}`;
	return {
		load: async () => (await api.get(`${base}/queue`)).data,
		search: async (query) =>
			(await api.get(`${base}/search`, { params: { q: query } })).data
				?.tracks ?? [],
		add: async (trackIds) => {
			await api.post(`${base}/queue`, { trackIds });
		},
		remove: async (itemId) => {
			await api.delete(`${base}/queue/${itemId}`);
		},
	};
}

export function guestQueueClient(token: string): PartyQueueClient {
	const headers = { [GUEST_HEADER]: token };
	const base = "/music/party/guest";
	return {
		load: async () =>
			(await guestClient.get(`${base}/queue`, { headers })).data,
		search: async (query) =>
			(
				await guestClient.get(`${base}/search`, {
					headers,
					params: { q: query },
				})
			).data?.tracks ?? [],
		add: async (trackIds) => {
			await guestClient.post(`${base}/queue`, { trackIds }, { headers });
		},
		remove: async (itemId) => {
			await guestClient.delete(`${base}/queue/${itemId}`, { headers });
		},
	};
}

// Host only.

export async function setApprovalRequired(
	partyId: number,
	approvalRequired: boolean,
): Promise<void> {
	await api.patch(`/music/party/${partyId}/queue/settings`, {
		approvalRequired,
	});
}

export async function decideSong(
	partyId: number,
	itemId: number,
	decision: "approve" | "reject",
): Promise<void> {
	await api.post(`/music/party/${partyId}/queue/${itemId}/${decision}`);
}

export async function reorderQueue(
	partyId: number,
	itemIds: number[],
): Promise<void> {
	await api.put(`/music/party/${partyId}/queue/order`, { itemIds });
}

export async function playNextSong(
	partyId: number,
): Promise<{ nowPlaying: PartyQueueEntry | null }> {
	return (await api.post(`/music/party/${partyId}/queue/next`)).data;
}

// The track a party_queue socket message moved the party to, or null when it did not move.
export function nowPlayingTrackOf(message: {
	type?: unknown;
	nowPlaying?: unknown;
}): number | null {
	if (message.type !== "party_queue" || !message.nowPlaying) return null;
	const entry = message.nowPlaying as PartyQueueEntry;
	return entry.track?.id ?? null;
}
