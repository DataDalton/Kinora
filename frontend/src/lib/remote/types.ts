import type {
	PlaybackMarkerKind,
	SessionMediaType,
	PlaybackNextItem,
} from "@/lib/api/playback";

export type DeviceKind = "browser" | "tv" | "phone";

export interface RemoteTrack {
	index: number;
	label: string;
}

// What a device is playing, as it reports it over the realtime socket.
export interface RemoteState {
	playing: boolean;
	mediaType: SessionMediaType | null;
	mediaId: number | null;
	title: string | null;
	position: number;
	duration: number;
	paused: boolean;
	volume: number;
	muted: boolean;
	subtitle: string | null;
	imageUrl: string | null;
	audioTracks: RemoteTrack[];
	subtitleTracks: RemoteTrack[];
	audioIndex: number | null;
	subtitleIndex: number | null;
	next: PlaybackNextItem | null;
	// The part a skip button jumps past right now, ending at end seconds.
	skip?: { kind: PlaybackMarkerKind; end: number } | null;
	// The next episode card while it shows. secondsLeft is null without a countdown.
	upNext?: {
		title: string;
		imageUrl: string | null;
		secondsLeft: number | null;
	} | null;
}

export interface RemoteDevice {
	deviceId: string;
	name: string;
	kind: DeviceKind;
	capabilities: Record<string, unknown>;
	state: RemoteState | null;
	updatedAt: number | null;
}

export type RemoteCommandName =
	| "play"
	| "pause"
	| "seek"
	| "stop"
	| "next"
	| "volume"
	| "load"
	| "audio"
	| "subtitle"
	// Hides the next episode card and stops its countdown.
	| "cancelNext";

export interface RemoteCommand {
	command: RemoteCommandName;
	position?: number;
	volume?: number;
	muted?: boolean;
	mediaType?: SessionMediaType;
	mediaId?: number;
	// Audio or subtitle stream index. A subtitle command without one turns subtitles off.
	index?: number;
	fromDeviceId?: string;
}

export const IDLE_STATE: RemoteState = {
	playing: false,
	mediaType: null,
	mediaId: null,
	title: null,
	position: 0,
	duration: 0,
	paused: true,
	volume: 1,
	muted: false,
	subtitle: null,
	imageUrl: null,
	audioTracks: [],
	subtitleTracks: [],
	audioIndex: null,
	subtitleIndex: null,
	next: null,
	skip: null,
	upNext: null,
};

// The address that starts an item in the player at a position.
export function playPath(
	mediaType: SessionMediaType,
	mediaId: number,
	position?: number,
): string {
	const start =
		position !== undefined && position > 0
			? `?t=${Math.floor(position)}`
			: "";
	return `/play/${mediaType}/${mediaId}${start}`;
}
