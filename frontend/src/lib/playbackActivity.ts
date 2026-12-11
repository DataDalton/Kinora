"use client";

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useRealtime } from "@/contexts/RealtimeContext";

// Live play sessions and host load for the transcode dashboard, from GET
// /playback/activity. Reading it keeps the server sampling, so the query refetches
// well inside the server's watched window while a dashboard is open. Between reads the
// stream service's figures arrive over the realtime socket every few seconds.

export interface GpuLoad {
	index: number;
	name: string;
	utilization: number | null;
	encoderUtilization: number | null;
	decoderUtilization: number | null;
	memoryUsedBytes: number | null;
	memoryTotalBytes: number | null;
}

export interface HostLoad {
	cpu: { percent: number | null; perCore: number[]; cores: number | null };
	memory: { totalBytes: number | null; usedBytes: number | null };
	gpus: GpuLoad[];
}

export interface LiveSessionStats {
	bytesSent: number;
	bytesPerSecond: number | null;
	encoder: "gpu" | "cpu" | null;
	hardware: string | null;
	rendition: string | null;
	sharedWith: number;
	ffmpeg: "converting" | "paused" | "idle" | "done" | null;
	ffmpegRuns: number;
	segment: number | null;
	segmentStart: number | null;
	lastRequestSecondsAgo: number;
}

// One sample of the load charts, from GET /playback/activity's loadHistory or a live message.
// GPU values are those of the busiest card, network is every session's bytes sent per second.
export interface LoadPoint {
	at: number;
	cpu: number | null;
	memory: number | null;
	gpu: number | null;
	encoder: number | null;
	decoder: number | null;
	networkBytesPerSecond: number | null;
	conversions: number | null;
}

export interface LiveStats {
	at: number;
	loadPoint?: LoadPoint;
	host: HostLoad;
	encoderSlots: { used: number; limit: number | null; gpu: string | null };
	runningConversions: number;
	cache: { usedBytes: number | null; maxBytes: number };
	sessions: Record<string, LiveSessionStats>;
}

export interface SourceVideo {
	codec: string | null;
	width: number | null;
	height: number | null;
	hdrType: string | null;
	fps: number | null;
}

export interface ActivitySession {
	playSessionId: string;
	user: { id: number | null; username: string | null };
	profile: { id: number | null; name: string | null };
	device: {
		name: string | null;
		browser: string | null;
		os: string | null;
		kind: string | null;
		address: string | null;
	};
	remote: boolean | null;
	media: {
		mediaType: string;
		mediaId: number;
		title: string;
		subtitle?: string | null;
		posterUrl?: string | null;
		backdropUrl?: string | null;
	};
	method: "direct" | "remux" | "audio" | "transcode" | string;
	streamType: string | null;
	reasons: string[];
	video: {
		source: SourceVideo;
		action: string | null;
		codec: string | null;
		height: number | null;
		bitrate: number | null;
		toneMap: boolean;
		burnSubtitle: boolean;
	} | null;
	audio: {
		source: {
			codec: string | null;
			channels: number | null;
			language: string | null;
			bitRate: number | null;
		} | null;
		action: string | null;
		codec: string | null;
		channels: number | null;
		bitrate: number | null;
	};
	rung: { height: number | null; bitrate: number | null } | null;
	duration: number | null;
	position: number | null;
	paused: boolean;
	positionAt: number | null;
	startedAt: string | null;
	live: LiveSessionStats | null;
}

export interface HostSummary {
	sampledAt: number | null;
	load: HostLoad | null;
	encoderSlots: { used: number; limit: number | null; gpu: string | null };
	conversions: {
		active: number;
		running: number | null;
		limit: number;
		automatic: boolean;
	};
	cache: { usedBytes: number | null; maxBytes: number } | null;
}

export interface PlaybackActivity {
	sessions: ActivitySession[];
	host: HostSummary;
	// Load points of the last LOAD_WINDOW_SECONDS, oldest first.
	loadHistory: LoadPoint[];
	watchedSeconds: number;
	now: number;
}

export interface PlaybackHistoryEntry {
	id: number;
	playSessionId: string;
	userId: number | null;
	username: string | null;
	profileName: string | null;
	deviceName: string | null;
	remote: boolean | null;
	mediaType: string;
	mediaId: number;
	title: string | null;
	subtitle: string | null;
	method: string;
	streamType: string | null;
	details: {
		reasons?: string[];
		decision?: Record<string, unknown>;
		video?: SourceVideo | null;
	};
	duration: number | null;
	startPosition: number | null;
	lastPosition: number | null;
	startedAt: string | null;
	endedAt: string | null;
	watchedSeconds: number | null;
	endReason: string | null;
	stoppedBy: number | null;
	stopMessage: string | null;
}

export const ACTIVITY_PERMISSION = "system.settings";
export const playbackActivityQueryKey = ["playback-activity"];
// Refetch interval of the activity list. It keeps the server sampling and catches
// sessions whose start or end message was missed.
const ACTIVITY_REFETCH_MS = 10_000;
// How far back the load charts reach, matching the server's history window.
export const LOAD_WINDOW_SECONDS = 600;

// The server's points and the live ones joined in time order, one per sample time, and
// only those inside the chart window ending at the newest point.
export function mergeLoadPoints(
	stored: LoadPoint[],
	live: LoadPoint[],
): LoadPoint[] {
	const byTime = new Map<number, LoadPoint>();
	for (const point of [...stored, ...live]) byTime.set(point.at, point);
	const points = [...byTime.values()].sort((a, b) => a.at - b.at);
	const newest = points.length ? points[points.length - 1].at : 0;
	return points.filter((point) => point.at >= newest - LOAD_WINDOW_SECONDS);
}

export async function fetchPlaybackActivity(): Promise<PlaybackActivity> {
	const response = await api.get("/playback/activity");
	return response.data as PlaybackActivity;
}

export async function stopPlayback(
	playSessionId: string,
	message: string,
): Promise<void> {
	await api.post(`/playback/activity/${playSessionId}/stop`, {
		message: message.trim() || null,
	});
}

export async function fetchPlaybackHistory(
	limit: number,
	offset: number,
): Promise<{ items: PlaybackHistoryEntry[]; total: number }> {
	const response = await api.get("/playback/history", {
		params: { limit, offset },
	});
	return response.data;
}

// The live sessions with the newest stream figures merged in. Live figures from the
// socket replace the ones the last read carried.
export function usePlaybackActivity(enabled: boolean) {
	const queryClient = useQueryClient();
	const realtime = useRealtime();
	const [live, setLive] = useState<LiveStats | null>(null);
	// Load points from live messages since the page opened, added to the stored history.
	const [livePoints, setLivePoints] = useState<LoadPoint[]>([]);
	const query = useQuery({
		queryKey: playbackActivityQueryKey,
		queryFn: fetchPlaybackActivity,
		enabled,
		refetchInterval: ACTIVITY_REFETCH_MS,
		refetchIntervalInBackground: false,
		staleTime: 0,
	});

	useEffect(() => {
		if (!realtime || !enabled) return;
		return realtime.subscribe((message) => {
			if (message.type === "playback_activity_stats" && message.stats) {
				const stats = message.stats as LiveStats;
				setLive(stats);
				const point = stats.loadPoint;
				if (point)
					setLivePoints((points) =>
						mergeLoadPoints([], [...points, point]),
					);
			} else if (message.type === "playback_activity_changed") {
				queryClient.invalidateQueries({
					queryKey: playbackActivityQueryKey,
				});
			}
		});
	}, [realtime, enabled, queryClient]);

	const data = query.data;
	if (!data) return { ...query, activity: null };
	const useLive = live !== null && live.at >= (data.host.sampledAt ?? 0);
	const loadHistory = mergeLoadPoints(data.loadHistory ?? [], livePoints);
	const activity: PlaybackActivity = useLive
		? {
				...data,
				loadHistory,
				sessions: data.sessions.map((session) => ({
					...session,
					live: live.sessions[session.playSessionId] ?? session.live,
				})),
				host: {
					...data.host,
					sampledAt: live.at,
					load: live.host,
					encoderSlots: live.encoderSlots,
					conversions: {
						...data.host.conversions,
						running: live.runningConversions,
					},
					cache: live.cache,
				},
			}
		: { ...data, loadHistory };
	return { ...query, activity };
}

// The position a session has reached now, moving on from its last report while it plays.
export function currentPosition(
	session: ActivitySession,
	nowSeconds: number,
): number | null {
	if (session.position === null) return null;
	if (session.paused || session.positionAt === null) return session.position;
	const moved = Math.max(0, nowSeconds - session.positionAt);
	const position = session.position + moved;
	return session.duration ? Math.min(position, session.duration) : position;
}

export function formatBitrate(
	bitsPerSecond: number | null | undefined,
): string {
	if (!bitsPerSecond || !Number.isFinite(bitsPerSecond)) return "unknown";
	if (bitsPerSecond >= 1_000_000)
		return `${(bitsPerSecond / 1_000_000).toFixed(1)} Mbps`;
	return `${Math.round(bitsPerSecond / 1000)} kbps`;
}

export function percentLabel(value: number | null | undefined): string {
	return value === null || value === undefined
		? "n/a"
		: `${Math.round(value)}%`;
}
