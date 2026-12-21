"use client";

import {
	useCallback,
	useContext,
	useEffect,
	useRef,
	useState,
	type RefObject,
} from "react";
import { QueryClientContext } from "@tanstack/react-query";
import type {
	PlaybackSession,
	PlaybackSubtitleTrack,
	SessionMediaType,
} from "@/lib/api/playback";
import {
	getSubtitleSyncStatus,
	normalizeSubtitleStyle,
	saveSubtitleOffset,
	saveSubtitleStyle,
	startSubtitleSync,
	type SubtitleStyle,
	type SubtitleSyncJob,
} from "@/lib/api/subtitles";
import {
	ACTIVE_PROFILE_QUERY_KEY,
	getActiveProfile,
	PROFILES_QUERY_KEY,
} from "@/lib/api/watch";
import { apiErrorMessage } from "@/lib/apiError";
import {
	adjustCues,
	cueLineCounter,
	cueWidthMeter,
} from "@/lib/playback/subtitles/cueTiming";
import {
	clampOffset,
	OFFSET_SAVE_DELAY_MS,
} from "@/lib/playback/subtitles/offset";
import {
	createAssRenderer,
	createPgsRenderer,
	type SubtitleRenderer,
} from "@/lib/playback/subtitles/renderers";
import {
	CUE_LINE_HEIGHT,
	cueFontFamily,
	cueFontPixels,
	cueLineForPercent,
	cueStyleRules,
	RAISED_CUE_LINE,
} from "@/lib/playback/subtitles/style";
import {
	mergeTracks,
	withReadableBytes,
	renderModeFor,
	vttUrlOf,
	type SubtitleRenderMode,
} from "@/lib/playback/subtitles/tracks";
import { withCleanup } from "@/lib/withCleanup";

// Time between sync status checks.
const SYNC_POLL_MS = 1000;
// Time a size or height slider rests before its value is saved to the profile.
const STYLE_SAVE_DELAY_MS = 400;

interface SubtitleOptions {
	videoRef: RefObject<HTMLVideoElement | null>;
	// An empty element over the video that holds the canvas of ASS and PGS renderers.
	overlayRef: RefObject<HTMLDivElement | null>;
	session: PlaybackSession | null;
	// An extra keeps its delays in the player and has no sync, which belong to library items.
	mediaType: SessionMediaType;
	mediaId: number;
	fileId?: number;
	// The client drawn track that is showing, or null when subtitles are off.
	activeIndex: number | null;
	// Called with a track that a download or a sync added, so the player can show it.
	onTrackReady: (track: PlaybackSubtitleTrack) => void;
	// Saves each delay change to the profile. Party guests have no profile, so their delay
	// stays in the player.
	persistOffsets?: boolean;
	// Height in pixels of the controls along the bottom while they show, or zero. Text cues
	// anchored to the bottom move up to stay readable above them.
	bottomClearancePx?: number;
	// For a file still downloading, how many of its bytes the subtitles inside it are read
	// from, or null to keep the links of the session.
	readableBytes?: number | null;
}

// Values that belong to one session and reset when a new session starts.
interface SessionScoped<T> {
	sessionId: string | null;
	value: T;
}

// The id of the profile this device plays as. Throws where there is none.
async function activeProfileId(): Promise<number> {
	const profile = await getActiveProfile();
	if (!profile) throw new Error("No profile");
	return profile.id;
}

// Starts a sync. Throws when the server names no task to follow.
async function startSyncJob(
	...request: Parameters<typeof startSubtitleSync>
): Promise<SubtitleSyncJob> {
	const job = await startSubtitleSync(...request);
	if (job.state === "running" && !job.taskId)
		throw new Error("The server gave no sync task.");
	return job;
}

// The subtitle state of the video player: tracks added during playback, the delay per
// track, the profile's text style, sync jobs and the canvas renderers for ASS and PGS.
export function useSubtitles({
	videoRef,
	overlayRef,
	session,
	mediaType,
	mediaId,
	fileId,
	activeIndex,
	onTrackReady,
	persistOffsets = true,
	bottomClearancePx = 0,
	readableBytes = null,
}: SubtitleOptions) {
	const sessionId = session?.playSessionId ?? null;
	const queryClient = useContext(QueryClientContext);

	const [added, setAdded] = useState<SessionScoped<PlaybackSubtitleTrack[]>>({
		sessionId: null,
		value: [],
	});
	const [offsets, setOffsets] = useState<
		SessionScoped<Record<number, number>>
	>({ sessionId: null, value: {} });
	const [styleOverride, setStyleOverride] = useState<SubtitleStyle | null>(
		null,
	);
	const [styleSaving, setStyleSaving] = useState(false);
	const [styleError, setStyleError] = useState<string | null>(null);
	const [offsetError, setOffsetError] = useState<string | null>(null);
	const [syncJob, setSyncJob] = useState<SubtitleSyncJob | null>(null);
	const [syncError, setSyncError] = useState<string | null>(null);
	// Tracks whose canvas renderer failed in this session, by index.
	const [failed, setFailed] = useState<SessionScoped<number[]>>({
		sessionId: null,
		value: [],
	});

	const addedTracks = added.sessionId === sessionId ? added.value : [];
	const offsetValues = offsets.sessionId === sessionId ? offsets.value : {};
	const failedTracks = failed.sessionId === sessionId ? failed.value : [];
	const tracks = mergeTracks(
		withReadableBytes(session?.subtitleTracks ?? [], readableBytes),
		addedTracks,
	);
	const activeTrack =
		activeIndex === null
			? null
			: (tracks.find((track) => track.index === activeIndex) ?? null);

	// A track whose canvas renderer failed falls back to its WebVTT version when it has one.
	let renderMode: SubtitleRenderMode | null = activeTrack
		? renderModeFor(activeTrack)
		: null;
	let rendererError: string | null = null;
	if (activeTrack && failedTracks.includes(activeTrack.index)) {
		if (vttUrlOf(activeTrack)) {
			renderMode = "vtt";
		} else {
			renderMode = null;
			rendererError = "This browser could not draw these subtitles.";
		}
	}

	const offsetMs = activeTrack
		? (offsetValues[activeTrack.index] ?? activeTrack.offsetMs ?? 0)
		: 0;
	const style =
		styleOverride ?? normalizeSubtitleStyle(session?.subtitleStyle);

	const addTrack = useCallback(
		(track: PlaybackSubtitleTrack) => {
			setAdded((current) => ({
				sessionId,
				value: [
					...(current.sessionId === sessionId
						? current.value
						: []
					).filter((existing) => existing.index !== track.index),
					track,
				],
			}));
			onTrackReady(track);
		},
		[sessionId, onTrackReady],
	);

	// Pending offset saves by track, written after the slider settles.
	const saveTimers = useRef(new Map<number, number>());
	const saveContext = useRef({ mediaType, mediaId, fileId, sessionId });
	useEffect(() => {
		saveContext.current = { mediaType, mediaId, fileId, sessionId };
	});

	const setOffset = useCallback(
		(trackIndex: number, nextMs: number) => {
			const value = clampOffset(nextMs);
			setOffsets((current) => ({
				sessionId,
				value: {
					...(current.sessionId === sessionId ? current.value : {}),
					[trackIndex]: value,
				},
			}));
			if (!persistOffsets || saveContext.current.mediaType === "extra")
				return;
			const timers = saveTimers.current;
			const pending = timers.get(trackIndex);
			if (pending !== undefined) window.clearTimeout(pending);
			timers.set(
				trackIndex,
				window.setTimeout(() => {
					timers.delete(trackIndex);
					const {
						mediaType: type,
						mediaId: id,
						fileId: file,
						sessionId: liveSession,
					} = saveContext.current;
					if (type === "extra") return;
					saveSubtitleOffset(
						{
							mediaType: type,
							mediaId: id,
							...(file !== undefined ? { fileId: file } : {}),
							playSessionId: liveSession,
						},
						trackIndex,
						value,
					).then(
						(saved) => {
							setOffsetError(null);
							// The server may store a different value than was sent. It is shown
							// unless a newer change for the track is waiting to be saved.
							if (
								saved.offsetMs === value ||
								timers.has(trackIndex) ||
								saveContext.current.sessionId !== liveSession
							)
								return;
							setOffsets((current) =>
								current.sessionId === liveSession
									? {
											sessionId: liveSession,
											value: {
												...current.value,
												[trackIndex]: saved.offsetMs,
											},
										}
									: current,
							);
						},
						(error) =>
							setOffsetError(
								apiErrorMessage(
									error,
									"The subtitle delay could not be saved.",
								),
							),
					);
				}, OFFSET_SAVE_DELAY_MS),
			);
		},
		[sessionId, persistOffsets],
	);

	useEffect(() => {
		const timers = saveTimers.current;
		return () => {
			for (const timer of timers.values()) window.clearTimeout(timer);
			timers.clear();
		};
	}, []);

	const profileIdRef = useRef<number | null>(null);
	const persistStyle = useCallback(
		async (next: SubtitleStyle) => {
			setStyleSaving(true);
			setStyleError(null);
			await withCleanup(
				async () => {
					try {
						if (profileIdRef.current === null)
							profileIdRef.current = await activeProfileId();
						await saveSubtitleStyle(profileIdRef.current, next);
						if (queryClient) {
							void queryClient.invalidateQueries({
								queryKey: PROFILES_QUERY_KEY,
							});
							void queryClient.invalidateQueries({
								queryKey: ACTIVE_PROFILE_QUERY_KEY,
							});
						}
					} catch (error) {
						setStyleError(
							apiErrorMessage(
								error,
								"The subtitle style could not be saved to the profile.",
							),
						);
					}
				},
				() => {
					setStyleSaving(false);
				},
			);
		},
		[queryClient],
	);
	// Slider moves of the size and height are saved once the slider settles. Other changes
	// save at once.
	const styleRef = useRef(style);
	useEffect(() => {
		styleRef.current = style;
	});
	const styleSaveTimerRef = useRef<number | null>(null);
	useEffect(
		() => () => {
			if (styleSaveTimerRef.current !== null)
				window.clearTimeout(styleSaveTimerRef.current);
		},
		[],
	);
	const saveStyle = useCallback(
		async (next: SubtitleStyle) => {
			const previous = styleRef.current;
			styleRef.current = next;
			setStyleOverride(next);
			if (styleSaveTimerRef.current !== null) {
				window.clearTimeout(styleSaveTimerRef.current);
				styleSaveTimerRef.current = null;
			}
			const sliderOnly =
				previous.size === next.size &&
				previous.color === next.color &&
				previous.background === next.background &&
				previous.position === next.position &&
				previous.font === next.font &&
				previous.boxColor === next.boxColor &&
				(previous.sizePercent !== next.sizePercent ||
					previous.positionPercent !== next.positionPercent ||
					previous.horizontalPercent !== next.horizontalPercent ||
					previous.boxOpacity !== next.boxOpacity);
			if (sliderOnly) {
				styleSaveTimerRef.current = window.setTimeout(() => {
					styleSaveTimerRef.current = null;
					void persistStyle(next);
				}, STYLE_SAVE_DELAY_MS);
				return;
			}
			await persistStyle(next);
		},
		[persistStyle],
	);

	// ::cue rules for the text subtitle style. They apply to the marked video element.
	const cueRules = cueStyleRules(style);
	useEffect(() => {
		const element = document.createElement("style");
		element.setAttribute("data-subtitle-style", "");
		element.textContent = cueRules;
		document.head.appendChild(element);
		return () => element.remove();
	}, [cueRules]);

	// Shifts and places the cues of the showing WebVTT track, again whenever it loads, and
	// lifts the cues at the bottom above the controls while they show.
	const raised = style.position === "raised";
	const textSize = style.size;
	const sizePercent = style.sizePercent ?? null;
	const positionPercent = style.positionPercent ?? null;
	const horizontalPercent = style.horizontalPercent ?? null;
	const fontFamily = cueFontFamily(style);
	const vttIndex = renderMode === "vtt" ? (activeTrack?.index ?? null) : null;
	// A new link replaces the track element, so the cues of the new one are placed again.
	const vttLink =
		vttIndex !== null && activeTrack ? vttUrlOf(activeTrack) : null;
	useEffect(() => {
		const video = videoRef.current;
		if (!video || vttIndex === null) return;
		const adjustmentNow = () => {
			const fontPx = cueFontPixels(
				textSize,
				window.innerHeight,
				sizePercent,
			);
			const linePx = fontPx * CUE_LINE_HEIGHT;
			return {
				offsetSeconds: offsetMs / 1000,
				line:
					positionPercent !== null
						? cueLineForPercent(
								positionPercent,
								video.clientHeight || window.innerHeight,
								linePx,
							)
						: raised
							? RAISED_CUE_LINE
							: null,
				clearance:
					bottomClearancePx > 0
						? {
								bottomPx: bottomClearancePx,
								linePx,
								lineCount: cueLineCounter(
									fontPx,
									video.clientWidth || window.innerWidth,
									fontFamily,
								),
							}
						: null,
				horizontal:
					horizontalPercent !== null
						? {
								percent: horizontalPercent,
								widthShare: cueWidthMeter(
									fontPx,
									video.clientWidth || window.innerWidth,
									fontFamily,
								),
							}
						: null,
			};
		};
		const apply = (redraw: boolean) => {
			const adjustment = adjustmentNow();
			for (
				let index = 0;
				index < (video.textTracks?.length ?? 0);
				index++
			) {
				const track = video.textTracks[index];
				if (track.id !== `sub-${vttIndex}`) continue;
				adjustCues(track, adjustment);
				// The browser keeps a cue on screen where it first drew it, so the track is
				// shown anew for moved cues to take their new place.
				if (redraw && track.mode === "showing") {
					track.mode = "hidden";
					track.mode = "showing";
				}
			}
		};
		// A mode change only places the cues, since showing the track anew fires another change.
		// A load redraws them, because a cue that was already on screen when the track was turned
		// on keeps its first place otherwise.
		const onChange = () => apply(false);
		const onRedraw = () => apply(true);
		apply(true);
		const element = video.querySelector(`track[id="sub-${vttIndex}"]`);
		element?.addEventListener("load", onRedraw);
		video.textTracks?.addEventListener?.("change", onChange);
		window.addEventListener("resize", onRedraw);
		return () => {
			element?.removeEventListener("load", onRedraw);
			video.textTracks?.removeEventListener?.("change", onChange);
			window.removeEventListener("resize", onRedraw);
		};
	}, [
		videoRef,
		vttIndex,
		offsetMs,
		raised,
		textSize,
		sizePercent,
		positionPercent,
		horizontalPercent,
		fontFamily,
		bottomClearancePx,
		vttLink,
		sessionId,
	]);

	// Starts the canvas renderer for the showing ASS or PGS track.
	const rendererRef = useRef<SubtitleRenderer | null>(null);
	const offsetRef = useRef(offsetMs);
	useEffect(() => {
		offsetRef.current = offsetMs;
		rendererRef.current?.setOffset(offsetMs / 1000);
	}, [offsetMs]);

	const canvasMode =
		renderMode === "ass" || renderMode === "pgs" ? renderMode : null;
	const canvasUrl =
		canvasMode === "ass"
			? (activeTrack?.assUrl ?? null)
			: canvasMode === "pgs"
				? (activeTrack?.supUrl ?? null)
				: null;
	const canvasIndex = canvasMode ? (activeTrack?.index ?? null) : null;
	const fontsUrl = session?.fontsUrl ?? null;
	const sessionFonts = session?.fonts ?? null;
	useEffect(() => {
		const video = videoRef.current;
		const overlay = overlayRef.current;
		if (
			!video ||
			!overlay ||
			!canvasMode ||
			!canvasUrl ||
			canvasIndex === null
		)
			return;
		let cancelled = false;
		let renderer: SubtitleRenderer | null = null;
		const canvas = document.createElement("canvas");
		canvas.setAttribute("data-subtitle-renderer", canvasMode);
		canvas.style.position = "absolute";
		canvas.style.pointerEvents = "none";
		if (canvasMode === "pgs") {
			canvas.style.inset = "0";
			canvas.style.width = "100%";
			canvas.style.height = "100%";
		}
		overlay.appendChild(canvas);
		const options = {
			video,
			canvas,
			url: canvasUrl,
			offsetSeconds: offsetRef.current / 1000,
		};
		const created =
			canvasMode === "ass"
				? createAssRenderer({
						...options,
						fontsUrl,
						fonts: sessionFonts,
					})
				: createPgsRenderer(options);
		created.then(
			(instance) => {
				if (cancelled) {
					instance.destroy();
					return;
				}
				renderer = instance;
				rendererRef.current = instance;
				instance.setOffset(offsetRef.current / 1000);
			},
			() => {
				if (cancelled) return;
				setFailed((current) => ({
					sessionId,
					value: [
						...(current.sessionId === sessionId
							? current.value
							: []),
						canvasIndex,
					],
				}));
			},
		);
		return () => {
			cancelled = true;
			if (renderer) {
				renderer.destroy();
				if (rendererRef.current === renderer)
					rendererRef.current = null;
			}
			canvas.remove();
		};
	}, [
		videoRef,
		overlayRef,
		canvasMode,
		canvasUrl,
		canvasIndex,
		fontsUrl,
		sessionFonts,
		sessionId,
	]);

	// A finished job hands its track over once, in the same update that marks it done, so the
	// menu never shows the finished message before the new track is selected.
	const handedOver = useRef<string | null>(null);
	const applySyncJob = useCallback(
		(job: SubtitleSyncJob) => {
			setSyncJob(job);
			if (
				job.state !== "done" ||
				!job.track ||
				handedOver.current === job.taskId
			)
				return;
			handedOver.current = job.taskId;
			addTrack(job.track);
		},
		[addTrack],
	);

	const startSync = useCallback(
		async (trackIndex: number) => {
			setSyncError(null);
			if (mediaType === "extra") {
				setSyncError("Sync is available for movies and episodes.");
				return;
			}
			const target = {
				mediaType,
				mediaId,
				...(fileId !== undefined ? { fileId } : {}),
				playSessionId: sessionId,
			};
			try {
				applySyncJob(await startSyncJob(target, trackIndex));
			} catch (error) {
				setSyncError(
					apiErrorMessage(error, "The sync could not start."),
				);
			}
		},
		[mediaType, mediaId, fileId, sessionId, applySyncJob],
	);

	// Checks a running sync job until it finishes, then adds its track.
	const runningTaskId =
		syncJob && syncJob.state === "running" && syncJob.taskId
			? syncJob.taskId
			: null;
	useEffect(() => {
		if (!runningTaskId) return;
		let active = true;
		const timer = window.setTimeout(() => {
			getSubtitleSyncStatus(runningTaskId).then(
				(job) => {
					if (active) applySyncJob({ ...job, taskId: runningTaskId });
				},
				(error) => {
					if (!active) return;
					setSyncJob(null);
					setSyncError(
						apiErrorMessage(
							error,
							"The sync status could not be read.",
						),
					);
				},
			);
		}, SYNC_POLL_MS);
		return () => {
			active = false;
			window.clearTimeout(timer);
		};
	}, [runningTaskId, syncJob, applySyncJob]);

	return {
		tracks,
		activeTrack,
		renderMode,
		rendererError,
		addTrack,
		offsetMs,
		setOffset,
		offsetError,
		style,
		saveStyle,
		styleSaving,
		styleError,
		syncJob,
		syncError,
		startSync,
	};
}

export type SubtitleControls = ReturnType<typeof useSubtitles>;
