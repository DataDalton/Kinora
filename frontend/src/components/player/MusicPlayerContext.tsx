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
import {
	CROSSFADE_MAX_SECONDS,
	DEFAULT_MUSIC_SETTINGS,
	normalizeMusicSettings,
	saveProfilePlayerSettings,
	type MusicSettings,
	type RepeatMode,
} from "@/lib/api/playerSettings";
import { getActiveProfile } from "@/lib/api/watch";
import {
	crossfadeGains,
	nextIndexOf,
	restoreOrder,
	shuffleAfter,
	shuffleFrom,
} from "@/lib/playback/musicQueue";
import { useSleepTimer } from "./useSleepTimer";
import { MusicOptionsContext, type MusicOptionsValue } from "./musicOptions";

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
// The element of a finished track is released after its ended event, or after this long
// past the end of a crossfade.
const RELEASE_AFTER_HANDOFF_MS = 3000;
// Steps of a crossfade's volume change.
const CROSSFADE_TICK_MS = 50;
// Time a crossfade slider rests before its value is saved.
const MUSIC_SAVE_DELAY_MS = 500;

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
	const handoffRef = useRef<{
		trackId: number;
		fromSlot: number;
		// Length of the crossfade that started the track, zero for a gapless start.
		fadeSeconds: number;
	} | null>(null);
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
	// Repeat, shuffle and crossfade from the profile, and the speed for this tab.
	const [musicSettings, setMusicSettings] = useState<MusicSettings>(
		DEFAULT_MUSIC_SETTINGS,
	);
	const [rate, setRateState] = useState(1);
	const [saveError, setSaveError] = useState<string | null>(null);
	// The queue in the order it was given, so turning shuffle off restores it.
	const originalQueueRef = useRef<MusicTrack[]>([]);
	// Share of the volume each element plays at, below one only during a crossfade.
	const fadeRef = useRef<[number, number]>([1, 1]);
	const crossfadeRef = useRef<{
		timer: number;
		from: number;
		to: number;
	} | null>(null);
	// The sleep timer's fade over its last seconds.
	const sleepFactorRef = useRef(1);
	const rateRef = useRef(1);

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
	const musicSettingsRef = useRef(musicSettings);
	useEffect(() => {
		queueRef.current = queue;
		indexRef.current = index;
		sessionOpenRef.current = sessionOpen;
		volumeRef.current = { volume, muted };
		musicSettingsRef.current = musicSettings;
		rateRef.current = rate;
	});

	const applyVolume = useCallback(
		(slot: number) => {
			const element = elementOf(slot);
			if (!element) return;
			const { volume: level, muted: silent } = volumeRef.current;
			gainGraph.apply(
				element,
				slotsRef.current[slot].gain,
				level * fadeRef.current[slot] * sleepFactorRef.current,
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

	// Ends a crossfade, playing the incoming element at its full share. An outgoing element
	// still playing stays silent until it is released.
	const finishCrossfade = useCallback(() => {
		const fade = crossfadeRef.current;
		if (!fade) return;
		window.clearInterval(fade.timer);
		crossfadeRef.current = null;
		fadeRef.current[fade.to] = 1;
		fadeRef.current[fade.from] = 0;
	}, []);

	// Ends what a slot holds. A session that never played ends at the start.
	const releaseSlot = useCallback((slot: number) => {
		const fade = crossfadeRef.current;
		if (fade && (fade.from === slot || fade.to === slot)) {
			window.clearInterval(fade.timer);
			crossfadeRef.current = null;
			fadeRef.current = [1, 1];
		}
		fadeRef.current[slot] = 1;
		const state = slotsRef.current[slot];
		if (state.reporter) state.reporter.stop();
		else if (state.session)
			stopPlaybackSession(state.session.playSessionId, 0).catch(() => {});
		state.detach?.();
		slotsRef.current[slot] = emptySlot(++slotSeqRef.current);
	}, []);

	const clearHandoffTimer = useCallback(() => {
		if (handoffTimerRef.current !== null) {
			window.clearTimeout(handoffTimerRef.current);
			handoffTimerRef.current = null;
		}
	}, []);

	// A new queue. With shuffle on it plays in shuffled order from the chosen track.
	const playQueue = useCallback((tracks: MusicTrack[], startIndex = 0) => {
		if (tracks.length === 0) return;
		const start = Math.min(Math.max(startIndex, 0), tracks.length - 1);
		originalQueueRef.current = tracks;
		if (musicSettingsRef.current.shuffle) {
			setQueue(shuffleFrom(tracks, start));
			setIndex(0);
		} else {
			setQueue(tracks);
			setIndex(start);
		}
		setPlayToken((token) => token + 1);
		setSessionOpen(true);
	}, []);

	// The next button. Repeat all goes from the last track to the first.
	const next = useCallback(() => {
		setSessionOpen(true);
		const target = nextIndexOf(
			index,
			queue.length,
			musicSettings.repeat === "all" ? "all" : "off",
		);
		if (target === null) return;
		if (target === index) {
			const audio = activeElement();
			if (audio) audio.currentTime = 0;
			return;
		}
		setIndex(target);
	}, [index, queue.length, musicSettings.repeat, activeElement]);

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

	// Pauses the active element, and the outgoing one of a crossfade too.
	const pauseAll = useCallback(() => {
		const fade = crossfadeRef.current;
		if (fade) {
			elementOf(fade.from)?.pause();
			finishCrossfade();
			applyVolume(fade.to);
		}
		activeElement()?.pause();
	}, [activeElement, elementOf, finishCrossfade, applyVolume]);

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
			pauseAll();
		}
	}, [sessionOpen, activeElement, pauseAll]);

	const pause = useCallback(() => {
		pauseAll();
	}, [pauseAll]);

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

	// The queue position that follows the playing track on its own, or null. A queue of one
	// track that repeats plays it again on the same element, so it has none.
	const followingIndex = useCallback((): number | null => {
		const target = nextIndexOf(
			indexRef.current,
			queueRef.current.length,
			musicSettingsRef.current.repeat,
		);
		return target === indexRef.current ? null : target;
	}, []);

	// Fades the outgoing element out and the incoming one in over the given seconds.
	const startCrossfade = useCallback(
		(from: number, to: number, seconds: number) => {
			finishCrossfade();
			fadeRef.current[to] = 0;
			fadeRef.current[from] = 1;
			applyVolume(to);
			applyVolume(from);
			const startedAt = Date.now();
			const timer = window.setInterval(() => {
				const progress = (Date.now() - startedAt) / (seconds * 1000);
				const gains = crossfadeGains(progress);
				fadeRef.current[to] = gains.incoming;
				fadeRef.current[from] = gains.outgoing;
				if (progress >= 1) finishCrossfade();
				applyVolume(to);
				applyVolume(from);
			}, CROSSFADE_TICK_MS);
			crossfadeRef.current = { timer, from, to };
		},
		[applyVolume, finishCrossfade],
	);

	// Starts the preloaded next track on the other element and makes it the active one,
	// fading across when fadeSeconds is above zero. Returns false when the next track is not
	// loaded there.
	const handOff = useCallback(
		(fadeSeconds = 0): boolean => {
			clearHandoffTimer();
			const from = activeSlotRef.current;
			const to = 1 - from;
			const target = slotsRef.current[to];
			const nextPosition = followingIndex();
			const nextTrack =
				nextPosition === null
					? undefined
					: queueRef.current[nextPosition];
			const element = elementOf(to);
			if (
				nextPosition === null ||
				!nextTrack ||
				!element ||
				!target.ready ||
				target.trackId !== nextTrack.id ||
				!sessionOpenRef.current
			)
				return false;
			handoffRef.current = {
				trackId: nextTrack.id,
				fromSlot: from,
				fadeSeconds,
			};
			activeSlotRef.current = to;
			if (fadeSeconds > 0) startCrossfade(from, to, fadeSeconds);
			else applyVolume(to);
			const result = element.play();
			if (result && typeof result.catch === "function")
				result.catch(() => {});
			setIndex(nextPosition);
			return true;
		},
		[
			clearHandoffTimer,
			elementOf,
			applyVolume,
			followingIndex,
			startCrossfade,
		],
	);

	// Loads the next track of the queue into the element that is not playing.
	const preloadNext = useCallback(() => {
		const nextPosition = followingIndex();
		const nextTrack =
			nextPosition === null ? undefined : queueRef.current[nextPosition];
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
				element.defaultPlaybackRate = rateRef.current;
				element.playbackRate = rateRef.current;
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
	}, [elementOf, releaseSlot, loadGain, gainGraph, followingIndex]);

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
					audio.defaultPlaybackRate = rateRef.current;
					audio.playbackRate = rateRef.current;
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
				timer = window.setTimeout(
					release,
					RELEASE_AFTER_HANDOFF_MS + handingOff.fadeSeconds * 1000,
				);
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
		clearHandoffTimer,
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
	}, [clearHandoffTimer, releaseSlot]);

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
	// The sleep timer pauses after a set time or at the end of the playing track, fading out
	// over its last seconds. Ending with the track stops the next one from starting.
	// Set when the sleep timer runs out and cleared when playback starts again. A timer that
	// ends with the track runs out as the position reaches the end, just before the ended
	// event, which must not start the next track then.
	const sleepStoppedRef = useRef(false);
	const stopForSleep = useCallback(() => {
		sleepStoppedRef.current = true;
		clearHandoffTimer();
		pauseAll();
	}, [clearHandoffTimer, pauseAll]);
	const sleep = useSleepTimer({
		position,
		endPosition: duration > 0 ? duration : null,
		onDone: stopForSleep,
	});
	const sleepFactor = sleep.state.volumeFactor;
	const sleepAtTrackEnd = sleep.timer?.kind === "item";
	useEffect(() => {
		sleepFactorRef.current = sleepFactor;
		applyVolume(0);
		applyVolume(1);
	}, [sleepFactor, applyVolume]);

	// Moves on when a track ends by itself: the same track again for repeat one, the next one,
	// or the first one again for repeat all.
	const advance = useCallback((): boolean => {
		const audio = activeElement();
		const target = nextIndexOf(index, queue.length, musicSettings.repeat);
		if (musicSettings.repeat === "one" || target === index) {
			if (!audio) return false;
			audio.currentTime = 0;
			const result = audio.play();
			if (result && typeof result.catch === "function")
				result.catch(() => {});
			return true;
		}
		if (target === null) return false;
		setSessionOpen(true);
		setIndex(target);
		return true;
	}, [activeElement, index, queue.length, musicSettings.repeat]);

	const nextRef = useRef(next);
	const previousRef = useRef(previous);
	const hasNextRef = useRef(false);
	const toggleRef = useRef(toggle);
	const handOffRef = useRef(handOff);
	const preloadNextRef = useRef(preloadNext);
	const advanceRef = useRef(advance);
	const sleepAtTrackEndRef = useRef(sleepAtTrackEnd);
	const clearSleepRef = useRef(sleep.chooseMinutes);
	useEffect(() => {
		toggleRef.current = toggle;
		nextRef.current = next;
		previousRef.current = previous;
		const following = nextIndexOf(
			index,
			queue.length,
			musicSettings.repeat,
		);
		hasNextRef.current =
			following !== null && following !== index && !sleepAtTrackEnd;
		handOffRef.current = handOff;
		preloadNextRef.current = preloadNext;
		advanceRef.current = advance;
		sleepAtTrackEndRef.current = sleepAtTrackEnd;
		clearSleepRef.current = sleep.chooseMinutes;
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
				if (isActive()) {
					sleepStoppedRef.current = false;
					setPlaying(true);
				}
			};
			const onPause = () => {
				if (isActive()) setPlaying(false);
			};
			const onTime = () => {
				if (!isActive()) return;
				setPosition(audio.currentTime);
				const remaining = audio.duration - audio.currentTime;
				if (!Number.isFinite(remaining) || !hasNextRef.current) return;
				if (sleepStoppedRef.current) return;
				if (remaining <= PRELOAD_LEAD_SECONDS) preloadNextRef.current();
				// A crossfade starts its length before the end, at most half the track.
				const fade = Math.min(
					musicSettingsRef.current.crossfadeSeconds,
					audio.duration / 2,
				);
				if (
					fade > 0 &&
					remaining <= fade &&
					remaining > HANDOFF_LEAD_SECONDS &&
					!audio.paused &&
					slotsRef.current[1 - slot].ready
				) {
					handOffRef.current(remaining / (audio.playbackRate || 1));
					return;
				}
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
				if (sleepAtTrackEndRef.current || sleepStoppedRef.current) {
					setPlaying(false);
					clearSleepRef.current(null);
					return;
				}
				if (handOffRef.current()) return;
				if (!advanceRef.current()) setPlaying(false);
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
					playbackRate: rate,
				});
			} catch {
				// Rejects positions past the end while the duration settles.
			}
		}
	}, [current, playing, position, duration, rate]);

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

	// Repeat, shuffle and crossfade come from the active profile and are saved back to it.
	const profileIdRef = useRef<number | null>(null);
	const musicSaveTimerRef = useRef<number | null>(null);
	useEffect(() => {
		let active = true;
		getActiveProfile().then(
			(profile) => {
				if (!active || !profile) return;
				profileIdRef.current = profile.id;
				if (profile.playerSettings)
					setMusicSettings(
						normalizeMusicSettings(profile.playerSettings.music),
					);
			},
			() => {},
		);
		return () => {
			active = false;
			if (musicSaveTimerRef.current !== null)
				window.clearTimeout(musicSaveTimerRef.current);
		};
	}, []);
	const changeMusicSettings = useCallback(
		(change: Partial<MusicSettings>, delayMs: number) => {
			const nextSettings = normalizeMusicSettings({
				...musicSettingsRef.current,
				...change,
			});
			musicSettingsRef.current = nextSettings;
			setMusicSettings(nextSettings);
			if (musicSaveTimerRef.current !== null)
				window.clearTimeout(musicSaveTimerRef.current);
			const save = async () => {
				musicSaveTimerRef.current = null;
				try {
					if (profileIdRef.current === null) {
						const profile = await getActiveProfile();
						if (!profile) return;
						profileIdRef.current = profile.id;
					}
					await saveProfilePlayerSettings(profileIdRef.current, {
						music: musicSettingsRef.current,
					});
					setSaveError(null);
				} catch {
					setSaveError("The music setting could not be saved.");
				}
			};
			if (delayMs > 0)
				musicSaveTimerRef.current = window.setTimeout(
					() => void save(),
					delayMs,
				);
			else void save();
		},
		[],
	);
	const setRepeat = useCallback(
		(repeatMode: RepeatMode) =>
			changeMusicSettings({ repeat: repeatMode }, 0),
		[changeMusicSettings],
	);
	// Turning shuffle on mixes the tracks after the playing one. Turning it off puts them back
	// in the order they were given. The playing track goes on either way.
	const setShuffle = useCallback(
		(shuffle: boolean) => {
			changeMusicSettings({ shuffle }, 0);
			const position = indexRef.current;
			setQueue((list) => {
				if (shuffle) return shuffleAfter(list, position);
				if (originalQueueRef.current.length === 0) return list;
				return restoreOrder(list, position, originalQueueRef.current);
			});
		},
		[changeMusicSettings],
	);
	const setCrossfadeSeconds = useCallback(
		(seconds: number) =>
			changeMusicSettings(
				{
					crossfadeSeconds: Math.min(
						Math.max(Math.round(seconds), 0),
						CROSSFADE_MAX_SECONDS,
					),
				},
				MUSIC_SAVE_DELAY_MS,
			),
		[changeMusicSettings],
	);
	// Speed applies to both elements, so the next track starts at it too.
	const setRate = useCallback(
		(value: number) => {
			rateRef.current = value;
			setRateState(value);
			for (const slot of [0, 1]) {
				const element = elementOf(slot);
				if (!element) continue;
				element.defaultPlaybackRate = value;
				element.playbackRate = value;
			}
		},
		[elementOf],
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
	const sleepSecondsLeft = sleep.state.secondsLeft;
	const options = useMemo<MusicOptionsValue>(
		() => ({
			...musicSettings,
			rate,
			sleepTimer: sleep.timer,
			sleepSecondsLeft,
			setRepeat,
			setShuffle,
			setCrossfadeSeconds,
			setRate,
			chooseSleepMinutes: sleep.chooseMinutes,
			chooseSleepAtTrackEnd: sleep.chooseItemEnd,
			saveError,
		}),
		[
			musicSettings,
			rate,
			sleep.timer,
			sleepSecondsLeft,
			setRepeat,
			setShuffle,
			setCrossfadeSeconds,
			setRate,
			sleep.chooseMinutes,
			sleep.chooseItemEnd,
			saveError,
		],
	);

	return (
		<MusicPlayerContext.Provider value={value}>
			<MusicProgressContext.Provider value={progress}>
				<MusicOptionsContext.Provider value={options}>
					{children}
					<audio ref={firstAudioRef} preload="auto" hidden />
					<audio ref={secondAudioRef} preload="auto" hidden />
				</MusicOptionsContext.Provider>
			</MusicProgressContext.Provider>
		</MusicPlayerContext.Provider>
	);
}
