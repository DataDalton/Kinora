"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { PlaybackSession, ShowPreferenceKind } from "@/lib/api/playback";
import {
	DEFAULT_AUDIO_SETTINGS,
	DEFAULT_PICTURE_SETTINGS,
	DEFAULT_PLAYER_SETTINGS,
	normalizeEqPresets,
	normalizePlayerSettings,
	saveProfileEqPresets,
	saveProfilePlayerSettings,
	saveTitlePlayerSettings,
	type AudioSettings,
	type EqPreset,
	type PictureSettings,
	type PlayerSettings,
	type PlayerSettingsPatch,
} from "@/lib/api/playerSettings";
import { getActiveProfile } from "@/lib/api/watch";
import { apiErrorMessage } from "@/lib/apiError";

// Time a change rests before it is saved, so a dragged slider saves once.
export const SETTINGS_SAVE_DELAY_MS = 500;

export type SettingsBlock = "audio" | "picture";

interface TitleState {
	// The title the state belongs to, such as "episode:12".
	key: string;
	settings: PlayerSettings;
	remembered: boolean;
	presets: EqPreset[];
}

export interface PlayerSettingsControl {
	settings: PlayerSettings;
	// True while the title keeps its own audio and picture settings.
	remembered: boolean;
	// False where a title cannot keep its own settings, such as extras and tracks.
	canRemember: boolean;
	eqPresets: EqPreset[];
	error: string | null;
	changeAudio: (audio: AudioSettings) => void;
	changePicture: (picture: PictureSettings) => void;
	reset: (block: SettingsBlock) => void;
	setRemembered: (remember: boolean) => void;
	saveEqPresets: (presets: EqPreset[]) => void;
}

const TITLE_KINDS: ShowPreferenceKind[] = ["movie", "episode", "anime_episode"];

function titleKey(session: PlaybackSession | null): string | null {
	return session
		? `${session.media.mediaType}:${session.media.mediaId}`
		: null;
}

function stateOf(session: PlaybackSession, key: string): TitleState {
	return {
		key,
		settings: normalizePlayerSettings(session.playerSettings),
		remembered: session.playerSettingsRemembered === true,
		presets: normalizeEqPresets(session.eqPresets),
	};
}

// The audio and picture settings of the video player. Changes apply at once and are saved
// after a short rest, to the profile or, while "Remember for this show" is on, to the title.
// A new session of the same title, such as after a quality change, keeps the changes made.
export function usePlayerSettings(
	session: PlaybackSession | null,
): PlayerSettingsControl {
	const key = titleKey(session);
	const [local, setLocal] = useState<TitleState | null>(null);
	const [error, setError] = useState<string | null>(null);
	const fromSession = useMemo(
		() => (session && key ? stateOf(session, key) : null),
		[session, key],
	);
	const current: TitleState | null =
		local && local.key === key ? local : fromSession;
	const settings = current?.settings ?? DEFAULT_PLAYER_SETTINGS;
	const remembered = current?.remembered ?? false;
	const presets = current?.presets ?? [];
	const kind = session?.media.mediaType as ShowPreferenceKind | undefined;
	const canRemember =
		session !== null && kind !== undefined && TITLE_KINDS.includes(kind);
	const titleId = session?.media.mediaId ?? null;

	const profileIdRef = useRef<number | null>(null);
	const profileId = useCallback(async () => {
		if (profileIdRef.current === null) {
			const profile = await getActiveProfile();
			if (!profile) throw new Error("No profile");
			profileIdRef.current = profile.id;
		}
		return profileIdRef.current;
	}, []);

	// The blocks waiting to be saved and where they go.
	const pendingRef = useRef<{
		blocks: Set<SettingsBlock>;
		timer: number | null;
	}>({ blocks: new Set(), timer: null });
	const latestRef = useRef({
		settings,
		remembered,
		kind,
		titleId,
		canRemember,
	});
	useEffect(() => {
		latestRef.current = {
			settings,
			remembered,
			kind,
			titleId,
			canRemember,
		};
	});

	const flush = useCallback(async () => {
		const pending = pendingRef.current;
		pending.timer = null;
		const blocks = [...pending.blocks];
		pending.blocks.clear();
		if (blocks.length === 0) return;
		const latest = latestRef.current;
		try {
			if (
				latest.remembered &&
				latest.canRemember &&
				latest.kind &&
				latest.titleId !== null
			) {
				await saveTitlePlayerSettings(latest.kind, latest.titleId, {
					audio: latest.settings.audio,
					picture: latest.settings.picture,
				});
			} else {
				const patch: PlayerSettingsPatch = {};
				if (blocks.includes("audio"))
					patch.audio = latest.settings.audio;
				if (blocks.includes("picture"))
					patch.picture = latest.settings.picture;
				await saveProfilePlayerSettings(await profileId(), patch);
			}
			setError(null);
		} catch (failure) {
			setError(
				apiErrorMessage(failure, "The setting could not be saved."),
			);
		}
	}, [profileId]);

	const schedule = useCallback(
		(block: SettingsBlock) => {
			const pending = pendingRef.current;
			pending.blocks.add(block);
			if (pending.timer !== null) window.clearTimeout(pending.timer);
			pending.timer = window.setTimeout(
				() => void flush(),
				SETTINGS_SAVE_DELAY_MS,
			);
		},
		[flush],
	);

	// A change still waiting is saved when the player closes.
	useEffect(
		() => () => {
			const pending = pendingRef.current;
			if (pending.timer !== null) {
				window.clearTimeout(pending.timer);
				void flush();
			}
		},
		[flush],
	);

	// The state the next change starts from. It moves with every change at once, so two
	// changes made in one event, such as saving a preset and then choosing it, build on each
	// other instead of the second one replacing the first.
	const currentRef = useRef(current);
	useEffect(() => {
		currentRef.current = current;
	});
	const update = useCallback((change: (state: TitleState) => TitleState) => {
		const base = currentRef.current;
		if (!base) return;
		const next = change(base);
		currentRef.current = next;
		latestRef.current = {
			...latestRef.current,
			settings: next.settings,
			remembered: next.remembered,
		};
		setLocal(next);
	}, []);

	const changeAudio = useCallback(
		(audio: AudioSettings) => {
			update((state) => ({
				...state,
				settings: { ...state.settings, audio },
			}));
			schedule("audio");
		},
		[update, schedule],
	);

	const changePicture = useCallback(
		(picture: PictureSettings) => {
			update((state) => ({
				...state,
				settings: { ...state.settings, picture },
			}));
			schedule("picture");
		},
		[update, schedule],
	);

	const reset = useCallback(
		(block: SettingsBlock) => {
			if (block === "audio")
				changeAudio({
					...DEFAULT_AUDIO_SETTINGS,
					// The TV's choice is not shown on the web, so a web reset keeps it.
					keepSurroundOverArc: settings.audio.keepSurroundOverArc,
				});
			else changePicture(DEFAULT_PICTURE_SETTINGS);
		},
		[changeAudio, changePicture, settings.audio.keepSurroundOverArc],
	);

	const setRemembered = useCallback(
		(remember: boolean) => {
			if (!canRemember || !kind || titleId === null) return;
			update((state) => ({ ...state, remembered: remember }));
			const pending = pendingRef.current;
			if (pending.timer !== null) window.clearTimeout(pending.timer);
			pending.timer = null;
			pending.blocks.clear();
			const startKey = key;
			if (remember) {
				saveTitlePlayerSettings(kind, titleId, {
					audio: settings.audio,
					picture: settings.picture,
				}).then(
					() => setError(null),
					(failure) =>
						setError(
							apiErrorMessage(
								failure,
								"The title's settings could not be saved.",
							),
						),
				);
				return;
			}
			// Forgetting the title's settings goes back to the profile's.
			saveTitlePlayerSettings(kind, titleId, null)
				.then(() => getActiveProfile())
				.then(
					(profile) => {
						setError(null);
						const own = profile?.playerSettings;
						if (!own) return;
						setLocal((state) =>
							state && state.key === startKey && !state.remembered
								? {
										...state,
										settings: {
											...state.settings,
											audio: own.audio,
											picture: own.picture,
										},
									}
								: state,
						);
					},
					(failure) =>
						setError(
							apiErrorMessage(
								failure,
								"The title's settings could not be forgotten.",
							),
						),
				);
		},
		[canRemember, kind, titleId, update, settings, key],
	);

	const saveEqPresets = useCallback(
		(next: EqPreset[]) => {
			update((state) => ({ ...state, presets: next }));
			void profileId()
				.then((id) => saveProfileEqPresets(id, next))
				.then(
					() => setError(null),
					(failure) =>
						setError(
							apiErrorMessage(
								failure,
								"The equalizer presets could not be saved.",
							),
						),
				);
		},
		[update, profileId],
	);

	return {
		settings,
		remembered,
		canRemember,
		eqPresets: presets,
		error,
		changeAudio,
		changePicture,
		reset,
		setRemembered,
		saveEqPresets,
	};
}
