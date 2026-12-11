"use client";

import type { PlaybackNextItem, PlaybackSession } from "@/lib/api/playback";
import { audioTrackLabel, subtitleTrackLabel } from "@/lib/playback/labels";
import { clamp } from "@/lib/playback/time";
import { volumeStore } from "@/lib/playback/volumeStore";
import {
	SOURCE_PRIORITY,
	useRemotePresence,
	useRemoteSource,
} from "./RemotePresenceContext";
import {
	IDLE_STATE,
	playPath,
	type RemoteCommand,
	type RemoteState,
} from "./types";

// Applies a volume command to the volume shared by every player in the browser.
export function applyVolumeCommand(command: RemoteCommand): void {
	const current = volumeStore.getSnapshot();
	const volume =
		command.volume !== undefined
			? clamp(command.volume, 0, 1)
			: current.volume;
	volumeStore.set({
		volume,
		muted:
			command.muted ??
			(command.volume !== undefined ? volume === 0 : current.muted),
	});
}

// Plays or pauses a media element, for commands that name the wanted state.
export function applyMediaPlayback(
	media: HTMLMediaElement | null,
	action: "play" | "pause",
): void {
	if (!media) return;
	if (action === "pause") {
		media.pause();
		return;
	}
	const result = media.play();
	if (result && typeof result.catch === "function") result.catch(() => {});
}

export interface VideoPlayerControls {
	play: () => void;
	pause: () => void;
	seek: (seconds: number) => void;
	stop: () => void;
	next: (item: PlaybackNextItem) => void;
	selectAudio: (index: number) => void;
	selectSubtitle: (index: number | null) => void;
	cancelNext?: () => void;
}

export interface VideoSourceInput {
	session: PlaybackSession | null;
	playing: boolean;
	ended: boolean;
	currentTime: number;
	duration: number;
	volume: number;
	muted: boolean;
	textSubtitleIndex: number | null;
	nextItem: PlaybackNextItem | null;
	// The skip button and next episode card showing on the player, for remotes.
	skip?: RemoteState["skip"];
	upNext?: RemoteState["upNext"];
	controls: VideoPlayerControls;
}

// Registers the video player as this tab's device and carries out commands sent to it.
export function useRemoteVideoSource(input: VideoSourceInput): void {
	const remote = useRemotePresence();
	const { session } = input;
	const burnedIn = session?.subtitleTracks.find(
		(track) => track.index === session.selectedSubtitleIndex && !track.url,
	);
	const state = session
		? {
				...IDLE_STATE,
				playing: !input.ended,
				mediaType: session.media.mediaType,
				mediaId: session.media.mediaId,
				title: session.media.title,
				subtitle: session.media.subtitle,
				imageUrl: session.media.backdropUrl ?? session.media.posterUrl,
				position: input.currentTime,
				duration: input.duration,
				paused: !input.playing,
				volume: input.volume,
				muted: input.muted,
				audioTracks: session.audioTracks.map((track, position) => ({
					index: track.index,
					label: audioTrackLabel(track, position),
				})),
				subtitleTracks: session.subtitleTracks.map(
					(track, position) => ({
						index: track.index,
						label: subtitleTrackLabel(track, position),
					}),
				),
				audioIndex: session.selectedAudioIndex,
				subtitleIndex: burnedIn?.index ?? input.textSubtitleIndex,
				next: input.nextItem,
				skip: input.skip ?? null,
				upNext: input.upNext ?? null,
			}
		: IDLE_STATE;

	useRemoteSource(true, SOURCE_PRIORITY.video, state, (command) => {
		const { controls } = input;
		switch (command.command) {
			case "play":
				controls.play();
				break;
			case "pause":
				controls.pause();
				break;
			case "seek":
				if (command.position !== undefined)
					controls.seek(command.position);
				break;
			case "stop":
				controls.pause();
				controls.stop();
				break;
			case "next":
				if (input.nextItem) controls.next(input.nextItem);
				break;
			case "volume":
				applyVolumeCommand(command);
				break;
			case "audio":
				if (command.index !== undefined)
					controls.selectAudio(command.index);
				break;
			case "subtitle":
				controls.selectSubtitle(command.index ?? null);
				break;
			case "cancelNext":
				controls.cancelNext?.();
				break;
			case "load":
				if (!command.mediaType || command.mediaId === undefined) break;
				if (
					session &&
					command.mediaType === session.media.mediaType &&
					command.mediaId === session.media.mediaId
				) {
					controls.seek(command.position ?? 0);
					controls.play();
				} else {
					remote?.navigate(
						playPath(
							command.mediaType,
							command.mediaId,
							command.position,
						),
					);
				}
				break;
		}
	});
}

export interface MusicSourceInput {
	current: {
		id: number;
		title: string;
		artist: string | null;
		artworkUrl?: string | null;
	} | null;
	playing: boolean;
	position: number;
	duration: number;
	volume: number;
	muted: boolean;
	nextTrack: { id: number; title: string } | null;
	controls: {
		toggle: () => void;
		seek: (seconds: number) => void;
		next: () => void;
		close: () => void;
		playTrack: (id: number) => void;
	};
}

// Registers the music player as this tab's device while a track is loaded.
export function useRemoteMusicSource(input: MusicSourceInput): void {
	const remote = useRemotePresence();
	const { current } = input;
	const state = current
		? {
				...IDLE_STATE,
				playing: true,
				mediaType: "track" as const,
				mediaId: current.id,
				title: current.title,
				subtitle: current.artist,
				imageUrl: current.artworkUrl ?? null,
				position: input.position,
				duration: input.duration,
				paused: !input.playing,
				volume: input.volume,
				muted: input.muted,
				next: input.nextTrack
					? {
							mediaType: "track" as const,
							mediaId: input.nextTrack.id,
							title: input.nextTrack.title,
						}
					: null,
			}
		: IDLE_STATE;

	useRemoteSource(
		current !== null,
		SOURCE_PRIORITY.music,
		state,
		(command) => {
			const { controls } = input;
			switch (command.command) {
				case "play":
					if (!input.playing) controls.toggle();
					break;
				case "pause":
					if (input.playing) controls.toggle();
					break;
				case "seek":
					if (command.position !== undefined)
						controls.seek(command.position);
					break;
				case "stop":
					controls.close();
					break;
				case "next":
					controls.next();
					break;
				case "volume":
					applyVolumeCommand(command);
					break;
				case "load":
					if (command.mediaType === "track" && command.mediaId)
						controls.playTrack(command.mediaId);
					else if (command.mediaType && command.mediaId)
						remote?.navigate(
							playPath(
								command.mediaType,
								command.mediaId,
								command.position,
							),
						);
					break;
			}
		},
	);
}

// Registers an idle Watch mode tab, so another device can start an item on it.
export function useRemoteIdleSource(): void {
	const remote = useRemotePresence();
	useRemoteSource(true, SOURCE_PRIORITY.watch, IDLE_STATE, (command) => {
		if (command.command === "load" && command.mediaType && command.mediaId)
			remote?.navigate(
				playPath(command.mediaType, command.mediaId, command.position),
			);
		else if (command.command === "volume") applyVolumeCommand(command);
	});
}
