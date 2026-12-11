"use client";

import {
	createContext,
	useCallback,
	useContext,
	useEffect,
	useMemo,
	useRef,
	useState,
	type ReactNode,
} from "react";
import {
	createPlaybackSession,
	describePlaybackError,
	stopPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { getLibraryTrack, musicTrackFromLibrary } from "@/lib/api/music";
import { attachStream } from "@/lib/playback/attachStream";
import { detectCapabilities } from "@/lib/playback/capabilities";
import { MusicGainGraph } from "@/lib/playback/gainGraph";
import {
	loadTrackGainPlan,
	NO_GAIN,
	onGainModeChange,
	type GainPlan,
} from "@/lib/playback/replayGain";
import {
	startSessionReporting,
	type SessionReporter,
} from "@/lib/playback/sessionReporter";
import { useVolumeSetting } from "@/lib/playback/volumeStore";
import { useRemoteMusicSource } from "@/lib/remote/usePlayerSources";

export interface MusicTrack {
	id: number;
	title: string;
	artist: string | null;
	album?: string | null;
	artworkUrl?: string | null;
	duration?: number | null;
	// Links from the expanded player to the album and artist pages.
	albumId?: number | null;
	artistId?: number | null;
}

export interface MusicPlayerValue {
	queue: MusicTrack[];
	index: number;
	current: MusicTrack | null;
	playing: boolean;
	loading: boolean;
	error: string | null;
	// Replaces the queue and starts playing at startIndex.
	playQueue: (tracks: MusicTrack[], startIndex?: number) => void;
	toggle: () => void;
	pause: () => void;
	next: () => void;
	previous: () => void;
	seek: (seconds: number) => void;
	// Ends the track's playback session with its final position and keeps the queue, so the
	// bar stays and play opens a new session for the same track.
	stopSession: () => void;
	// Stops playback and clears the queue, which hides the bar.
	close: () => void;
}

// The playback position and track length, kept apart from MusicPlayerValue because the
// position changes several times a second. Only the bar and seek controls read it.
export interface MusicProgressValue {
	position: number;
	duration: number;
}

// Pressing previous after this many seconds restarts the track instead of going back.
const RESTART_THRESHOLD_SECONDS = 3;

const noop = () => {};

function stopPlaybackSessionOf(slot: { session: PlaybackSession | null }) {
	if (slot.session)
		stopPlaybackSession(slot.session.playSessionId, 0).catch(() => {});
}

// Pages rendered outside the provider, such as in tests, get a player that does nothing.
const inactivePlayer: MusicPlayerValue = {
	queue: [],
	index: 0,
	current: null,
	playing: false,
	loading: false,
	error: null,
	playQueue: noop,
	toggle: noop,
	pause: noop,
	next: noop,
	previous: noop,
	seek: noop,
	stopSession: noop,
	close: noop,
};

const inactiveProgress: MusicProgressValue = { position: 0, duration: 0 };

const MusicPlayerContext = createContext<MusicPlayerValue>(inactivePlayer);
const MusicProgressContext =
	createContext<MusicProgressValue>(inactiveProgress);

export function useMusicPlayer(): MusicPlayerValue {
	return useContext(MusicPlayerContext);
}

export function useMusicProgress(): MusicProgressValue {
	return useContext(MusicProgressContext);
}

// One of the two audio elements. The active one plays the current track. The other one
// loads the next track ahead of time, so the next track starts the moment the current one
// ends, and then becomes the active one.
interface AudioSlot {
	trackId: number | null;
	// Changes on every load into the slot, so a late answer for an older load is dropped.
	seq: number;
	session: PlaybackSession | null;
	detach: (() => void) | null;
	reporter: SessionReporter | null;
	// The stream is attached and the element can start.
	ready: boolean;
	// The loaded track's ReplayGain and the peak it is limited by.
	gain: GainPlan;
}

const emptySlot = (seq = 0): AudioSlot => ({
	trackId: null,
	seq,
	session: null,
	detach: null,
	reporter: null,
	ready: false,
	gain: NO_GAIN,
});

// The next track starts loading this many seconds before the current one ends.
export const PRELOAD_LEAD_SECONDS = 20;
// Within this many seconds of the end, the next track is started on a timer at the end
// itself, since timeupdate events come too far apart to start it on time.
export const HANDOFF_LEAD_SECONDS = 0.35;
// The element of a finished track is released after its ended event, or after this long.
const RELEASE_AFTER_HANDOFF_MS = 3000;

// Holds the music queue and two audio elements for the whole app, so playback continues
// across page navigation and the next track follows without a gap. Each track plays
// through its own playback session. Both elements play through one Web Audio graph that
// applies each track's ReplayGain, raising gains included, with a limiter at its peak.
// Where Web Audio is missing the element volume carries the gain, capped at full volume.
export function MusicPlayerProvider({ children }: { children: ReactNode }) {
	const firstAudioRef = useRef<HTMLAudioElement>(null);
	const secondAudioRef = useRef<HTMLAudioElement>(null);
	const [gainGraph] = useState(() => new MusicGainGraph());
	const slotsRef = useRef<[AudioSlot, AudioSlot]>([emptySlot(), emptySlot()]);
	const activeSlotRef = useRef(0);
	const slotSeqRef = useRef(0);
	// Set while the next track takes over from a preloaded slot. The track change that
	// follows adopts that slot instead of opening a session.
	const handoffRef = useRef<{ trackId: number; fromSlot: number } | null>(
		null,
	);
	const handoffTimerRef = useRef<number | null>(null);
	const [queue, setQueue] = useState<MusicTrack[]>([]);
	const [index, setIndex] = useState(0);
	// Changes on every playQueue call, so choosing the playing track again restarts it.
	const [playToken, setPlayToken] = useState(0);
	// False after stopSession, until play, next, previous or a new queue opens a session again.
	const [sessionOpen, setSessionOpen] = useState(true);
	const [playing, setPlaying] = useState(false);
	const [loading, setLoading] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [position, setPosition] = useState(0);
	const [mediaDuration, setMediaDuration] = useState(0);
	const { volume, muted } = useVolumeSetting();

	const current = queue[index] ?? null;
	const currentId = current?.id ?? null;
	const duration = mediaDuration || current?.duration || 0;

	const elementOf = useCallback(
		(slot: number): HTMLAudioElement | null =>
			slot === 0 ? firstAudioRef.current : secondAudioRef.current,
		[],
	);
	const activeElement = useCallback(
		() => elementOf(activeSlotRef.current),
		[elementOf],
	);

	// Latest values for listeners registered once.
	const queueRef = useRef(queue);
	const indexRef = useRef(index);
	const sessionOpenRef = useRef(sessionOpen);
	const volumeRef = useRef({ volume, muted });
	useEffect(() => {
		queueRef.current = queue;
		indexRef.current = index;
		sessionOpenRef.current = sessionOpen;
		volumeRef.current = { volume, muted };
	});

	const applyVolume = useCallback(
		(slot: number) => {
			const element = elementOf(slot);
			if (!element) return;
			const { volume: level, muted: silent } = volumeRef.current;
			gainGraph.apply(
				element,
				slotsRef.current[slot].gain,
				level,
				silent,
			);
		},
		[elementOf, gainGraph],
	);

	// Reads the track's ReplayGain into its slot and applies it once it arrives.
	const loadGain = useCallback(
		(slot: number, trackId: number, seq: number) => {
			loadTrackGainPlan(trackId).then((plan) => {
				const state = slotsRef.current[slot];
				if (state.seq !== seq) return;
				state.gain = plan;
				applyVolume(slot);
			});
		},
		[applyVolume],
	);

	// Ends what a slot holds. A session that never played ends at the start.
	const releaseSlot = useCallback((slot: number) => {
		const state = slotsRef.current[slot];
		if (state.reporter) state.reporter.stop();
		else if (state.session)
			stopPlaybackSession(state.session.playSessionId, 0).catch(() => {});
		state.detach?.();
		slotsRef.current[slot] = emptySlot(++slotSeqRef.current);
	}, []);

	const clearHandoffTimer = () => {
		if (handoffTimerRef.current !== null) {
			window.clearTimeout(handoffTimerRef.current);
			handoffTimerRef.current = null;
		}
	};

	const playQueue = useCallback((tracks: MusicTrack[], startIndex = 0) => {
		if (tracks.length === 0) return;
		setQueue(tracks);
		setIndex(Math.min(Math.max(startIndex, 0), tracks.length - 1));
		setPlayToken((token) => token + 1);
		setSessionOpen(true);
	}, []);

	const next = useCallback(() => {
		setSessionOpen(true);
		setIndex((value) => {
			const target = value + 1;
			return target < queue.length ? target : value;
		});
	}, [queue.length]);

	const previous = useCallback(() => {
		setSessionOpen(true);
		const audio = activeElement();
		if (audio && audio.currentTime > RESTART_THRESHOLD_SECONDS) {
			audio.currentTime = 0;
			return;
		}
		setIndex((value) => (value > 0 ? value - 1 : value));
		if (index === 0 && audio) audio.currentTime = 0;
	}, [index, activeElement]);

	const toggle = useCallback(() => {
		const audio = activeElement();
		if (!audio) return;
		if (!sessionOpen) {
			setSessionOpen(true);
			return;
		}
		if (audio.paused) {
			const result = audio.play();
			if (result && typeof result.catch === "function")
				result.catch(() => {});
		} else {
			audio.pause();
		}
	}, [sessionOpen, activeElement]);

	const pause = useCallback(() => {
		activeElement()?.pause();
	}, [activeElement]);

	const seek = useCallback(
		(seconds: number) => {
			const audio = activeElement();
			if (audio) audio.currentTime = Math.max(seconds, 0);
		},
		[activeElement],
	);

	const stopSession = useCallback(() => {
		activeElement()?.pause();
		setSessionOpen(false);
		setLoading(false);
	}, [activeElement]);

	const close = useCallback(() => {
		activeElement()?.pause();
		setQueue([]);
		setIndex(0);
		setError(null);
	}, [activeElement]);

	// Starts the preloaded next track on the other element and makes it the active one.
	// Returns false when the next track is not loaded there.
	const handOff = useCallback((): boolean => {
		clearHandoffTimer();
		const from = activeSlotRef.current;
		const to = 1 - from;
		const target = slotsRef.current[to];
		const nextTrack = queueRef.current[indexRef.current + 1];
		const element = elementOf(to);
		if (
			!nextTrack ||
			!element ||
			!target.ready ||
			target.trackId !== nextTrack.id ||
			!sessionOpenRef.current
		)
			return false;
		handoffRef.current = { trackId: nextTrack.id, fromSlot: from };
		activeSlotRef.current = to;
		applyVolume(to);
		const result = element.play();
		if (result && typeof result.catch === "function")
			result.catch(() => {});
		setIndex((value) => value + 1);
		return true;
	}, [elementOf, applyVolume]);

	// Loads the next track of the queue into the element that is not playing.
	const preloadNext = useCallback(() => {
		const nextTrack = queueRef.current[indexRef.current + 1];
		if (!nextTrack || !sessionOpenRef.current) return;
		const slot = 1 - activeSlotRef.current;
		if (slotsRef.current[slot].trackId === nextTrack.id) return;
		const element = elementOf(slot);
		if (!element) return;
		releaseSlot(slot);
		const seq = ++slotSeqRef.current;
		slotsRef.current[slot] = { ...emptySlot(seq), trackId: nextTrack.id };
		loadGain(slot, nextTrack.id, seq);
		const isCurrent = () => slotsRef.current[slot].seq === seq;
		(async () => {
			try {
				const capabilities = await detectCapabilities();
				const session = await createPlaybackSession({
					mediaType: "track",
					mediaId: nextTrack.id,
					capabilities,
				});
				if (!isCurrent()) {
					stopPlaybackSession(session.playSessionId, 0).catch(
						() => {},
					);
					return;
				}
				slotsRef.current[slot].session = session;
				gainGraph.prepareSource(element, session.streamUrl);
				const detach = await attachStream(element, session, {
					startPosition: session.startPosition,
					onFatalError: () => {
						// The track opens its own session when its turn comes.
						if (isCurrent()) slotsRef.current[slot].ready = false;
					},
				});
				if (!isCurrent()) {
					detach();
					return;
				}
				element.preload = "auto";
				slotsRef.current[slot].detach = detach;
				slotsRef.current[slot].ready = true;
			} catch {
				// The next track opens its session when it starts instead.
				if (isCurrent()) {
					stopPlaybackSessionOf(slotsRef.current[slot]);
					slotsRef.current[slot] = emptySlot(++slotSeqRef.current);
				}
			}
		})();
	}, [elementOf, releaseSlot, loadGain, gainGraph]);

	// Opens a session for the current track, plays it and reports progress until the track
	// changes or the queue is cleared. A track loaded ahead of time plays from its element.
	useEffect(() => {
		if (currentId === null || !sessionOpen) {
			// Nothing plays, so a track loaded ahead of time is not needed either.
			for (const slot of [0, 1])
				if (slotsRef.current[slot].trackId !== null) releaseSlot(slot);
			return;
		}
		const active = activeSlotRef.current;
		const standby = 1 - active;
		const handoff = handoffRef.current;
		handoffRef.current = null;
		let slot = active;
		let cancelled = false;

		const reportOn = (target: number) => {
			const state = slotsRef.current[target];
			const element = elementOf(target);
			if (!state.session || !element) return;
			state.reporter = startSessionReporting(element, state.session, {
				onLimitReached: (reason) => setError(reason),
			});
		};

		const standbyState = slotsRef.current[standby];
		if (handoff && handoff.trackId === currentId) {
			// The next track already plays on the element that became active.
			reportOn(active);
			const element = elementOf(active);
			setError(null);
			setLoading(false);
			setPosition(element?.currentTime ?? 0);
			setMediaDuration(
				element && Number.isFinite(element.duration)
					? element.duration
					: 0,
			);
		} else if (
			standbyState.trackId === currentId &&
			standbyState.ready &&
			standbyState.session
		) {
			// The listener skipped to the track that was loaded ahead of time.
			releaseSlot(active);
			activeSlotRef.current = standby;
			slot = standby;
			applyVolume(standby);
			reportOn(standby);
			setError(null);
			setLoading(false);
			setPosition(0);
			setMediaDuration(0);
			const element = elementOf(standby);
			const result = element?.play();
			if (result && typeof result.catch === "function")
				result.catch(() => {});
		} else {
			const audio = elementOf(active);
			if (!audio) return;
			if (standbyState.trackId !== null) releaseSlot(standby);
			const seq = ++slotSeqRef.current;
			slotsRef.current[active] = {
				...emptySlot(seq),
				trackId: currentId,
			};
			applyVolume(active);
			loadGain(active, currentId, seq);
			setError(null);
			setLoading(true);
			setPosition(0);
			setMediaDuration(0);
			(async () => {
				try {
					const capabilities = await detectCapabilities();
					const session = await createPlaybackSession({
						mediaType: "track",
						mediaId: currentId,
						capabilities,
					});
					if (cancelled || slotsRef.current[active].seq !== seq) {
						// The track changed while the session was opening.
						stopPlaybackSession(session.playSessionId, 0).catch(
							() => {},
						);
						return;
					}
					gainGraph.prepareSource(audio, session.streamUrl);
					const detach = await attachStream(audio, session, {
						startPosition: session.startPosition,
						onFatalError: (message) => {
							if (!cancelled) {
								setError(message);
								setLoading(false);
							}
						},
					});
					const state = slotsRef.current[active];
					if (cancelled || state.seq !== seq) {
						detach();
						stopPlaybackSession(session.playSessionId, 0).catch(
							() => {},
						);
						return;
					}
					state.session = session;
					state.detach = detach;
					state.ready = true;
					reportOn(active);
					const result = audio.play();
					if (result && typeof result.catch === "function")
						result.catch(() => {});
				} catch (failure) {
					if (!cancelled) {
						setError(describePlaybackError(failure));
						setLoading(false);
					}
				}
			})();
		}

		return () => {
			cancelled = true;
			clearHandoffTimer();
			const handingOff = handoffRef.current;
			if (handingOff && handingOff.fromSlot === slot) {
				// The finished track plays its last moment out, so its session reports the
				// end, and is released after that.
				const element = elementOf(slot);
				const slots = slotsRef;
				const seq = slots.current[slot].seq;
				let timer = 0;
				const release = () => {
					element?.removeEventListener("ended", release);
					window.clearTimeout(timer);
					if (slots.current[slot].seq === seq) releaseSlot(slot);
				};
				element?.addEventListener("ended", release);
				timer = window.setTimeout(release, RELEASE_AFTER_HANDOFF_MS);
				return;
			}
			releaseSlot(slot);
		};
	}, [
		currentId,
		// A queue holding the same track twice in a row changes only the index.
		index,
		playToken,
		sessionOpen,
		elementOf,
		releaseSlot,
		applyVolume,
		loadGain,
		gainGraph,
	]);

	// Ends both sessions when the player goes away.
	useEffect(() => {
		const slots = slotsRef;
		return () => {
			clearHandoffTimer();
			if (slots.current[0].trackId !== null) releaseSlot(0);
			if (slots.current[1].trackId !== null) releaseSlot(1);
		};
	}, [releaseSlot]);

	useEffect(() => {
		applyVolume(0);
		applyVolume(1);
	}, [volume, muted, applyVolume]);

	// A changed ReplayGain mode applies to the loaded tracks at once.
	useEffect(
		() =>
			onGainModeChange(() => {
				for (const slot of [0, 1]) {
					const state = slotsRef.current[slot];
					if (state.trackId !== null)
						loadGain(slot, state.trackId, state.seq);
				}
			}),
		[loadGain],
	);

	// Latest handlers for the element and Media Session listeners registered once.
	const nextRef = useRef(next);
	const previousRef = useRef(previous);
	const hasNextRef = useRef(false);
	const toggleRef = useRef(toggle);
	const handOffRef = useRef(handOff);
	const preloadNextRef = useRef(preloadNext);
	useEffect(() => {
		toggleRef.current = toggle;
		nextRef.current = next;
		previousRef.current = previous;
		hasNextRef.current = index < queue.length - 1;
		handOffRef.current = handOff;
		preloadNextRef.current = preloadNext;
	});

	// Both elements carry the listeners, and only events of the active one count.
	useEffect(() => {
		const elements = [firstAudioRef.current, secondAudioRef.current];
		const removers: Array<() => void> = [];
		elements.forEach((audio, slot) => {
			if (!audio) return;
			const isActive = () => activeSlotRef.current === slot;
			const onPlay = () => {
				gainGraph.activate();
				if (isActive()) setPlaying(true);
			};
			const onPause = () => {
				if (isActive()) setPlaying(false);
			};
			const onTime = () => {
				if (!isActive()) return;
				setPosition(audio.currentTime);
				const remaining = audio.duration - audio.currentTime;
				if (!Number.isFinite(remaining) || !hasNextRef.current) return;
				if (remaining <= PRELOAD_LEAD_SECONDS) preloadNextRef.current();
				if (
					remaining <= HANDOFF_LEAD_SECONDS &&
					!audio.paused &&
					handoffTimerRef.current === null &&
					slotsRef.current[1 - slot].ready
				) {
					handoffTimerRef.current = window.setTimeout(
						() => {
							handoffTimerRef.current = null;
							if (isActive() && !audio.paused)
								handOffRef.current();
						},
						Math.max(remaining, 0) * 1000,
					);
				}
			};
			const onDuration = () => {
				if (isActive() && Number.isFinite(audio.duration))
					setMediaDuration(audio.duration);
			};
			const onReady = () => {
				if (isActive()) setLoading(false);
			};
			const onEnded = () => {
				if (!isActive()) return;
				if (handOffRef.current()) return;
				if (hasNextRef.current) nextRef.current();
				else setPlaying(false);
			};
			const listeners: Array<[string, () => void]> = [
				["play", onPlay],
				["pause", onPause],
				["timeupdate", onTime],
				["durationchange", onDuration],
				["canplay", onReady],
				["playing", onReady],
				["ended", onEnded],
			];
			for (const [name, handler] of listeners)
				audio.addEventListener(name, handler);
			removers.push(() => {
				for (const [name, handler] of listeners)
					audio.removeEventListener(name, handler);
			});
		});
		return () => removers.forEach((remove) => remove());
	}, [gainGraph]);

	// Browsers let an audio context start after a click or key press, so the graph asks then
	// while a track is loaded.
	useEffect(() => {
		const activate = () => {
			if (slotsRef.current.some((slot) => slot.trackId !== null))
				gainGraph.activate();
		};
		const names = ["pointerdown", "keydown"];
		for (const name of names)
			document.addEventListener(name, activate, { capture: true });
		return () => {
			for (const name of names)
				document.removeEventListener(name, activate, { capture: true });
		};
	}, [gainGraph]);

	// Lock screen, headset and keyboard media keys.
	useEffect(() => {
		const mediaSession =
			typeof navigator !== "undefined"
				? navigator.mediaSession
				: undefined;
		if (!mediaSession) return;
		const handlers: Array<[MediaSessionAction, MediaSessionActionHandler]> =
			[
				[
					"play",
					() => {
						if (activeElement()?.paused) toggleRef.current();
					},
				],
				["pause", () => activeElement()?.pause()],
				["previoustrack", () => previousRef.current()],
				["nexttrack", () => nextRef.current()],
				[
					"seekto",
					(details) => {
						const audio = activeElement();
						if (audio && details.seekTime !== undefined)
							audio.currentTime = details.seekTime;
					},
				],
				[
					"seekbackward",
					(details) => {
						const audio = activeElement();
						if (audio)
							audio.currentTime = Math.max(
								audio.currentTime - (details.seekOffset ?? 10),
								0,
							);
					},
				],
				[
					"seekforward",
					(details) => {
						const audio = activeElement();
						if (audio)
							audio.currentTime += details.seekOffset ?? 10;
					},
				],
			];
		for (const [action, handler] of handlers) {
			try {
				mediaSession.setActionHandler(action, handler);
			} catch {
				// Browsers throw for actions they do not support.
			}
		}
		return () => {
			for (const [action] of handlers) {
				try {
					mediaSession.setActionHandler(action, null);
				} catch {
					// Same as above.
				}
			}
		};
	}, [activeElement]);

	useEffect(() => {
		const mediaSession =
			typeof navigator !== "undefined"
				? navigator.mediaSession
				: undefined;
		if (!mediaSession) return;
		if (!current) {
			mediaSession.metadata = null;
			return;
		}
		if (typeof MediaMetadata === "undefined") return;
		mediaSession.metadata = new MediaMetadata({
			title: current.title,
			artist: current.artist ?? "",
			album: current.album ?? "",
			artwork: current.artworkUrl
				? [{ src: current.artworkUrl, sizes: "500x500" }]
				: [],
		});
	}, [current]);

	useEffect(() => {
		const mediaSession =
			typeof navigator !== "undefined"
				? navigator.mediaSession
				: undefined;
		if (!mediaSession) return;
		mediaSession.playbackState = current
			? playing
				? "playing"
				: "paused"
			: "none";
		if (duration > 0 && mediaSession.setPositionState) {
			try {
				mediaSession.setPositionState({
					duration,
					position: Math.min(position, duration),
					playbackRate: 1,
				});
			} catch {
				// Rejects positions past the end while the duration settles.
			}
		}
	}, [current, playing, position, duration]);

	// Starts a track sent from another device once its title, artist, album and artwork are
	// read from the library. A later request replaces an earlier one still loading. When the
	// details cannot be read the track still plays under a generic title.
	const remoteTrackRequest = useRef(0);
	const playRemoteTrack = useCallback(
		(id: number) => {
			const request = ++remoteTrackRequest.current;
			getLibraryTrack(id).then(
				(track) => {
					if (request === remoteTrackRequest.current)
						playQueue([musicTrackFromLibrary(track)]);
				},
				() => {
					if (request === remoteTrackRequest.current)
						playQueue([
							{
								id,
								title: "Sent from another device",
								artist: null,
							},
						]);
				},
			);
		},
		[playQueue],
	);

	// Registers the music player as a play-on device while a track is loaded.
	const nextTrack = queue[index + 1] ?? null;
	useRemoteMusicSource({
		current,
		playing,
		position,
		duration,
		volume,
		muted,
		nextTrack,
		controls: {
			toggle,
			seek,
			next,
			close,
			playTrack: playRemoteTrack,
		},
	});

	const value = useMemo<MusicPlayerValue>(
		() => ({
			queue,
			index,
			current,
			playing,
			loading,
			error,
			playQueue,
			toggle,
			pause,
			next,
			previous,
			seek,
			stopSession,
			close,
		}),
		[
			queue,
			index,
			current,
			playing,
			loading,
			error,
			playQueue,
			toggle,
			pause,
			next,
			previous,
			seek,
			stopSession,
			close,
		],
	);
	const progress = useMemo<MusicProgressValue>(
		() => ({ position, duration }),
		[position, duration],
	);

	return (
		<MusicPlayerContext.Provider value={value}>
			<MusicProgressContext.Provider value={progress}>
				{children}
				<audio ref={firstAudioRef} preload="auto" hidden />
				<audio ref={secondAudioRef} preload="auto" hidden />
			</MusicProgressContext.Provider>
		</MusicPlayerContext.Provider>
	);
}
