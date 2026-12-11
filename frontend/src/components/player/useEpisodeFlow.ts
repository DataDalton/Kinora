"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
	PlaybackMarker,
	PlaybackNextItem,
	PlaybackSession,
} from "@/lib/api/playback";
import { getActiveProfile } from "@/lib/api/watch";
import {
	autoplayStreak,
	DEFAULT_STILL_WATCHING_AFTER,
	markerAt,
	setAutoplayStreak,
	upNextStart,
	UP_NEXT_COUNTDOWN_SECONDS,
	usableMarkers,
} from "@/lib/playback/markers";

// The profile settings that decide what the player does on its own.
export interface EpisodeFlowPrefs {
	autoSkipIntro: boolean;
	autoSkipCredits: boolean;
	// Episodes started on their own in a row before asking. Zero never asks.
	stillWatchingAfter: number;
}

const DEFAULT_PREFS: EpisodeFlowPrefs = {
	autoSkipIntro: false,
	autoSkipCredits: false,
	stillWatchingAfter: DEFAULT_STILL_WATCHING_AFTER,
};

// A seek back this far before the card's start shows a dismissed card again later.
const REARM_MARGIN_SECONDS = 1;

interface EpisodeFlowInput {
	session: PlaybackSession | null;
	currentTime: number;
	duration: number;
	playing: boolean;
	ended: boolean;
	nextItem: PlaybackNextItem | null;
	seekTo: (seconds: number) => void;
	pause: () => void;
	onNext: (item: PlaybackNextItem) => void;
	// Settings to use instead of the active profile's, for tests and embedding.
	prefs?: EpisodeFlowPrefs;
	// Autoplay chosen in the player for this show, in place of the session's value.
	autoplay?: boolean | null;
}

export interface UpNextState {
	item: PlaybackNextItem;
	// Seconds until the next item starts, or null when autoplay is off for the profile.
	secondsLeft: number | null;
}

export interface EpisodeFlow {
	// The marker the skip button jumps past, or null when none shows.
	skipMarker: PlaybackMarker | null;
	skip: () => void;
	upNext: UpNextState | null;
	playNext: () => void;
	cancelNext: () => void;
	stillWatching: boolean;
	keepWatching: () => void;
	dismissStillWatching: () => void;
}

function markerKey(marker: PlaybackMarker): string {
	return `${marker.kind}:${marker.start}`;
}

// Reads the active profile's skip and still watching settings once per player, and only
// for items with markers or a next item, where they matter.
function useProfilePrefs(
	needed: boolean,
	override?: EpisodeFlowPrefs,
): EpisodeFlowPrefs {
	const [loaded, setLoaded] = useState<EpisodeFlowPrefs | null>(null);
	useEffect(() => {
		if (override || !needed) return;
		let active = true;
		Promise.resolve()
			.then(getActiveProfile)
			.then(
				(profile) => {
					if (!active || !profile) return;
					setLoaded({
						autoSkipIntro: profile.autoSkipIntro === true,
						autoSkipCredits: profile.autoSkipCredits === true,
						stillWatchingAfter:
							profile.stillWatchingAfter ??
							DEFAULT_STILL_WATCHING_AFTER,
					});
				},
				() => {},
			);
		return () => {
			active = false;
		};
	}, [override, needed]);
	return override ?? loaded ?? DEFAULT_PREFS;
}

// Skip buttons, automatic skips, the next episode card with its countdown and the still
// watching prompt, driven by the playing position.
export function useEpisodeFlow({
	session,
	currentTime,
	duration,
	playing,
	ended,
	nextItem,
	seekTo,
	pause,
	onNext,
	prefs: prefsOverride,
	autoplay: autoplayChoice = null,
}: EpisodeFlowInput): EpisodeFlow {
	const markers = useMemo(
		() => usableMarkers(session?.markers),
		[session?.markers],
	);
	const prefs = useProfilePrefs(
		markers.length > 0 || nextItem !== null,
		prefsOverride,
	);
	const autoplay = autoplayChoice ?? session?.autoplayNext !== false;
	const cardStart = nextItem ? upNextStart(markers, duration) : null;
	const inCardRange =
		cardStart !== null && (ended || currentTime >= cardStart);

	const [dismissed, setDismissed] = useState(false);
	const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
	const [stillWatching, setStillWatching] = useState(false);
	// Markers skipped on their own, keyed by item and marker, so each skips once.
	const autoSkippedRef = useRef(new Set<string>());
	const playSessionId = session?.playSessionId;
	const mediaKey = session
		? `${session.media.mediaType}:${session.media.mediaId}`
		: null;

	// Another item starts fresh. A new session of the same item, such as after a quality
	// change, keeps the dismissal.
	const [shownMediaKey, setShownMediaKey] = useState(mediaKey);
	if (shownMediaKey !== mediaKey) {
		setShownMediaKey(mediaKey);
		setDismissed(false);
		setStillWatching(false);
	}

	// Seeking back before the card shows it again when the position returns.
	if (
		dismissed &&
		cardStart !== null &&
		!ended &&
		currentTime < cardStart - REARM_MARGIN_SECONDS
	) {
		setDismissed(false);
	}

	const showCard = inCardRange && !dismissed && !stillWatching && !!nextItem;

	// The countdown starts each time the card appears and stops when it goes.
	const [cardWasShown, setCardWasShown] = useState(false);
	if (cardWasShown !== showCard) {
		setCardWasShown(showCard);
		setSecondsLeft(showCard && autoplay ? UP_NEXT_COUNTDOWN_SECONDS : null);
	}

	// Any key or tap means someone is watching.
	useEffect(() => {
		const reset = () => setAutoplayStreak(0);
		document.addEventListener("keydown", reset);
		document.addEventListener("pointerdown", reset);
		return () => {
			document.removeEventListener("keydown", reset);
			document.removeEventListener("pointerdown", reset);
		};
	}, []);

	const startNext = useCallback(
		(automatic: boolean) => {
			if (!nextItem) return;
			if (automatic) {
				const streak = autoplayStreak();
				const limit = prefs.stillWatchingAfter;
				if (limit > 0 && streak >= limit) {
					setStillWatching(true);
					setSecondsLeft(null);
					pause();
					return;
				}
				setAutoplayStreak(streak + 1);
			} else {
				setAutoplayStreak(0);
			}
			onNext(nextItem);
		},
		[nextItem, onNext, pause, prefs.stillWatchingAfter],
	);

	const startNextRef = useRef(startNext);
	const secondsLeftRef = useRef(secondsLeft);
	useEffect(() => {
		startNextRef.current = startNext;
		secondsLeftRef.current = secondsLeft;
	});

	// Counts down while the video plays or has ended. A pause holds the count.
	const counting = secondsLeft !== null && secondsLeft > 0;
	const running = playing || ended;
	useEffect(() => {
		if (!counting || !running) return;
		const timer = window.setInterval(() => {
			const left = secondsLeftRef.current;
			if (left === null) return;
			const next = Math.max(0, left - 1);
			secondsLeftRef.current = next;
			setSecondsLeft(next);
			if (next === 0) startNextRef.current(true);
		}, 1000);
		return () => window.clearInterval(timer);
	}, [counting, running]);

	const activeMarker = markerAt(markers, currentTime);

	// Automatic skips, once for each marker per item.
	useEffect(() => {
		if (!activeMarker || !playSessionId) return;
		const key = `${mediaKey}|${markerKey(activeMarker)}`;
		if (autoSkippedRef.current.has(key)) return;
		const isOpening =
			activeMarker.kind === "intro" || activeMarker.kind === "recap";
		if (isOpening && prefs.autoSkipIntro) {
			autoSkippedRef.current.add(key);
			seekTo(activeMarker.end);
		} else if (activeMarker.kind === "credits" && prefs.autoSkipCredits) {
			autoSkippedRef.current.add(key);
			if (nextItem && autoplay) startNextRef.current(true);
			else seekTo(activeMarker.end);
		}
	}, [
		activeMarker,
		playSessionId,
		mediaKey,
		prefs.autoSkipIntro,
		prefs.autoSkipCredits,
		nextItem,
		autoplay,
		seekTo,
	]);

	// The card offers the next episode during the credits, so Skip credits shows only
	// without it.
	const skipMarker =
		activeMarker && !(activeMarker.kind === "credits" && showCard)
			? activeMarker
			: null;

	const skip = useCallback(() => {
		if (skipMarker) seekTo(skipMarker.end);
	}, [skipMarker, seekTo]);

	return {
		skipMarker,
		skip,
		upNext:
			showCard && nextItem
				? { item: nextItem, secondsLeft: autoplay ? secondsLeft : null }
				: null,
		playNext: () => startNext(false),
		cancelNext: () => {
			setDismissed(true);
			setSecondsLeft(null);
		},
		stillWatching,
		keepWatching: () => {
			setStillWatching(false);
			startNext(false);
		},
		dismissStillWatching: () => {
			setStillWatching(false);
			setDismissed(true);
		},
	};
}
