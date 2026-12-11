"use client";

import {
	useEffect,
	useRef,
	useState,
	type ReactNode,
	type RefObject,
} from "react";
import { X } from "lucide-react";
import {
	getPlaybackSessionStats,
	type PlaybackMethod,
	type PlaybackSession,
	type PlaybackSessionStats,
	type PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import type { StreamStatsSource } from "@/lib/playback/attachStream";
import {
	audioTrackLabel,
	channelLabel,
	METHOD_LABELS,
} from "@/lib/playback/labels";
import { subtitleFormatName, trackName } from "@/lib/playback/subtitles/tracks";
import {
	bitrateLabel,
	hdrLabel,
	heightLabel,
	toneMapLabel,
} from "./QualityDetails";
import type { AdaptiveState } from "./QualityMenu";

// How often the figures read from the browser refresh.
const LOCAL_REFRESH_MS = 1000;
// How often the server's figures, such as the encoder, are asked for again.
const SERVER_REFRESH_MS = 5000;

// The buffer chart's scale reaches at least this many seconds.
const BUFFER_SCALE_FLOOR_S = 30;

// The fewest sample gaps a sparkline spreads across its width.
const MIN_SPARKLINE_SPAN = 10;

// Samples kept for the sparklines, one per local refresh.
const HISTORY_LENGTH = 60;

// Colours of the play methods, from a straight copy to a full conversion.
const METHOD_COLORS: Record<PlaybackMethod, string> = {
	direct: "#4ade80",
	remux: "#60a5fa",
	audio: "#60a5fa",
	transcode: "#fbbf24",
};

// The section headings and their colours.
const SECTION_COLORS = {
	Playback: "#38bdf8",
	Video: "#a78bfa",
	Audio: "#f472b6",
	Network: "#34d399",
	Server: "#fbbf24",
} as const;
type SectionName = keyof typeof SECTION_COLORS;

// Short container names from ffprobe's format names.
const CONTAINER_NAMES: Record<string, string> = {
	"matroska,webm": "Matroska (MKV)",
	matroska: "Matroska (MKV)",
	webm: "WebM",
	"mov,mp4,m4a,3gp,3g2,mj2": "MP4",
	mp4: "MP4",
	mpegts: "MPEG-TS",
	avi: "AVI",
};

export function containerLabel(
	container: string | null | undefined,
): string | null {
	if (!container) return null;
	return CONTAINER_NAMES[container] ?? container;
}

function codecLabel(codec: string | null | undefined): string | null {
	return codec ? codec.toUpperCase() : null;
}

function joined(parts: Array<string | null | undefined | false | 0>): string {
	return parts.filter(Boolean).join(" · ");
}

function fpsLabel(fps: number | null | undefined): string | null {
	if (!fps) return null;
	return `${Number.isInteger(fps) ? fps : fps.toFixed(3)} fps`;
}

// Bits per second as a rate with a unit.
function throughputLabel(bitsPerSecond: number | null): string | null {
	if (bitsPerSecond === null || !Number.isFinite(bitsPerSecond)) return null;
	return bitrateLabel(Math.max(1, bitsPerSecond));
}

// Seconds of media buffered in total, whose growth gives the arrival rate of a file stream.
function bufferedTotal(video: HTMLVideoElement): number {
	let total = 0;
	for (let index = 0; index < video.buffered.length; index++)
		total += video.buffered.end(index) - video.buffered.start(index);
	return total;
}

function bufferAhead(video: HTMLVideoElement): number {
	const { buffered, currentTime } = video;
	for (let index = 0; index < buffered.length; index++) {
		if (
			buffered.start(index) <= currentTime + 0.5 &&
			buffered.end(index) >= currentTime
		)
			return Math.max(0, buffered.end(index) - currentTime);
	}
	return 0;
}

interface LocalFigures {
	width: number;
	height: number;
	dropped: number | null;
	decoded: number | null;
	bufferSeconds: number;
	bufferedTotal: number;
	hls: ReturnType<StreamStatsSource["read"]> | null;
}

interface History {
	// Bits per second arriving over the network, or null before the first measure.
	throughput: Array<number | null>;
	buffer: number[];
}

// A small boxed chart of the recent values with a caption. The scale never drops below
// the given floor, so a quiet stream reads as low rather than as a full height line.
function Sparkline({
	values,
	color,
	label,
	caption,
	floor,
}: {
	values: Array<number | null>;
	color: string;
	label: string;
	caption: string;
	floor: number;
}) {
	const width = 120;
	const height = 30;
	const known = values.filter((value): value is number => value !== null);
	// Headroom above the highest sample keeps the line clear of the box edge.
	const top = Math.max(floor, ...known) * 1.15;
	// The caption takes the top strip, so the line draws below it.
	const chartTop = 12;
	// The samples so far spread over the whole box, so a fresh chart is readable at once.
	const step = width / Math.max(values.length - 1, MIN_SPARKLINE_SPAN);
	const coordinates = values
		.map((value, position) =>
			value === null
				? null
				: {
						x: position * step,
						y:
							height -
							2 -
							(Math.min(value, top) / top) *
								(height - 2 - chartTop),
					},
		)
		.filter((point): point is { x: number; y: number } => point !== null);
	const line = coordinates
		.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`)
		.join(" ");
	const area =
		coordinates.length > 1
			? `${coordinates[0].x.toFixed(1)},${height} ${line} ${coordinates[coordinates.length - 1].x.toFixed(1)},${height}`
			: "";
	return (
		<span
			className="relative shrink-0 rounded border overflow-hidden"
			style={{
				width,
				height,
				borderColor: "rgba(255, 255, 255, 0.18)",
				backgroundColor: "rgba(255, 255, 255, 0.04)",
			}}
		>
			<svg
				width={width}
				height={height}
				viewBox={`0 0 ${width} ${height}`}
				className="block"
				role="img"
				aria-label={label}
			>
				{area && <polygon points={area} fill={color} opacity={0.18} />}
				{coordinates.length > 1 && (
					<polyline
						points={line}
						fill="none"
						stroke={color}
						strokeWidth={1.75}
						strokeLinejoin="round"
						strokeLinecap="round"
					/>
				)}
				{coordinates.length === 1 && (
					<circle
						cx={coordinates[0].x - 2}
						cy={coordinates[0].y}
						r={1.75}
						fill={color}
					/>
				)}
			</svg>
			<span
				className="absolute text-white/70"
				style={{ top: 1, left: 4, fontSize: 9, lineHeight: "10px" }}
				aria-hidden="true"
			>
				{caption}
			</span>
		</span>
	);
}

function readLocal(
	video: HTMLVideoElement | null,
	source: StreamStatsSource | null,
): LocalFigures | null {
	if (!video) return null;
	const quality = video.getVideoPlaybackQuality?.();
	return {
		width: video.videoWidth,
		height: video.videoHeight,
		dropped: quality ? quality.droppedVideoFrames : null,
		decoded: quality ? quality.totalVideoFrames : null,
		bufferSeconds: bufferAhead(video),
		bufferedTotal: bufferedTotal(video),
		hls: source ? source.read() : null,
	};
}

export interface StatsOverlayProps {
	session: PlaybackSession;
	videoRef: RefObject<HTMLVideoElement | null>;
	statsSourceRef: RefObject<StreamStatsSource | null>;
	adaptive: AdaptiveState | null;
	// The subtitle showing and how it is drawn, or null when subtitles are off.
	subtitle: PlaybackSubtitleTrack | null;
	subtitleDrawing: string | null;
	playbackRate: number;
	// Distance from the top, so the overlay clears the title bar while it shows.
	top: number;
	onClose: () => void;
}

// Live figures about the stream in the player's top left corner, in compact monospace text.
export default function StatsOverlay({
	session,
	videoRef,
	statsSourceRef,
	adaptive,
	subtitle,
	subtitleDrawing,
	playbackRate,
	top,
	onClose,
}: StatsOverlayProps) {
	const [local, setLocal] = useState<LocalFigures | null>(null);
	const [history, setHistory] = useState<History>({
		throughput: [],
		buffer: [],
	});
	const previousRef = useRef<{ at: number; bufferedTotal: number } | null>(
		null,
	);
	// The rate of the stream, read by the refresh to turn buffered seconds into bits.
	const streamBitrateRef = useRef<number | null>(null);
	const [server, setServer] = useState<{
		playSessionId: string;
		stats: PlaybackSessionStats;
	} | null>(null);
	const playSessionId = session.playSessionId;

	useEffect(() => {
		const read = () => {
			const figures = readLocal(videoRef.current, statsSourceRef.current);
			setLocal(figures);
			if (!figures) return;
			const now = performance.now();
			const previous = previousRef.current;
			previousRef.current = {
				at: now,
				bufferedTotal: figures.bufferedTotal,
			};
			// HLS reports its own estimate. A file stream's rate is the media seconds that
			// arrived since the last refresh times the stream's bitrate.
			let throughput: number | null =
				figures.hls?.bandwidthEstimate ?? null;
			if (throughput === null && previous && streamBitrateRef.current) {
				const grown = figures.bufferedTotal - previous.bufferedTotal;
				const elapsed = (now - previous.at) / 1000;
				if (elapsed > 0 && grown >= 0)
					throughput = (grown / elapsed) * streamBitrateRef.current;
			}
			setHistory((current) => ({
				throughput: [...current.throughput, throughput].slice(
					-HISTORY_LENGTH,
				),
				buffer: [...current.buffer, figures.bufferSeconds].slice(
					-HISTORY_LENGTH,
				),
			}));
		};
		read();
		const timer = window.setInterval(read, LOCAL_REFRESH_MS);
		return () => window.clearInterval(timer);
	}, [videoRef, statsSourceRef]);

	useEffect(() => {
		let active = true;
		const load = () =>
			getPlaybackSessionStats(playSessionId).then(
				(stats) => {
					if (active && stats) setServer({ playSessionId, stats });
				},
				() => {},
			);
		void load();
		const timer = window.setInterval(load, SERVER_REFRESH_MS);
		return () => {
			active = false;
			window.clearInterval(timer);
		};
	}, [playSessionId]);

	const stats =
		server && server.playSessionId === playSessionId ? server.stats : null;
	const method = METHOD_LABELS[session.method];
	const quality = session.quality;
	const source = stats?.video ?? null;
	const output = stats?.output ?? null;
	const audio =
		session.audioTracks.find(
			(track) => track.index === session.selectedAudioIndex,
		) ?? null;
	const audioPosition = audio ? session.audioTracks.indexOf(audio) : 0;
	const hls = local?.hls ?? null;
	const adaptiveLevel =
		adaptive && adaptive.currentLevel !== null
			? adaptive.levels.find(
					(level) => level.index === adaptive.currentLevel,
				)
			: undefined;
	const currentBitrate =
		hls?.levelBitrate ??
		adaptiveLevel?.bitrate ??
		quality?.rungs[0]?.bitrate ??
		null;
	const sourceBitrate = stats?.sourceBitrate ?? quality?.source.bitrate;
	const segmentThroughput =
		hls?.lastSegmentBytes && hls.lastSegmentMs
			? (hls.lastSegmentBytes * 8 * 1000) / hls.lastSegmentMs
			: null;
	const hdr = hdrLabel(
		source?.hdrType ?? session.video?.hdrType ?? quality?.source.hdrType,
		quality?.source.dolbyVisionProfile,
	);
	const toneMapping = quality?.toneMap
		? joined([
				"To SDR",
				toneMapLabel(quality.toneMapMethod),
				quality.dolbyVisionReshape && "Dolby Vision reshaped",
			])
		: hdr
			? "Off, HDR sent as is"
			: null;
	const videoConverted = output?.videoAction === "convert";
	const audioConverted = output?.audioAction === "convert";

	useEffect(() => {
		streamBitrateRef.current = currentBitrate;
	}, [currentBitrate]);

	const latestThroughput =
		[...history.throughput].reverse().find((value) => value !== null) ??
		null;
	const methodColor = METHOD_COLORS[session.method];

	const sections: Array<{
		name: SectionName;
		rows: Array<{ label: string; value: ReactNode; chart?: ReactNode }>;
	}> = [
		{
			name: "Playback",
			rows: [
				{
					label: "Method",
					value: (
						<span className="block">
							<span
								className="flex items-center gap-1.5 font-semibold"
								style={{ color: methodColor }}
								data-testid="stats-method"
							>
								<span
									className="inline-block rounded-full"
									style={{
										width: 7,
										height: 7,
										backgroundColor: methodColor,
									}}
									aria-hidden="true"
								/>
								{method.title}
							</span>
							{session.reasons.length > 0 && (
								// The reasons sit on their own lines under the method, in the value column.
								<span className="flex flex-wrap gap-1 mt-1">
									{session.reasons.map((reason) => (
										<span
											key={reason}
											className="px-1.5 rounded border"
											style={{
												borderColor: `${methodColor}66`,
												backgroundColor: `${methodColor}1a`,
												lineHeight: "16px",
												fontSize: 11,
												fontFamily:
													"ui-sans-serif, system-ui, sans-serif",
											}}
										>
											{reason}
										</span>
									))}
								</span>
							)}
						</span>
					),
				},
				{
					label: "Delivery",
					value:
						session.streamType === "hls"
							? "HLS segments"
							: "Whole file",
				},
				{ label: "Container", value: containerLabel(stats?.container) },
				{
					label: "Subtitles",
					value: subtitle
						? joined([
								trackName(subtitle, 0),
								subtitleFormatName(subtitle),
								subtitleDrawing,
							])
						: "Off",
				},
				{
					label: "Speed",
					value: playbackRate === 1 ? null : `${playbackRate}x`,
				},
			],
		},
		{
			name: "Video",
			rows: [
				{
					label: "In",
					value:
						joined([
							codecLabel(source?.codec ?? session.video?.codec),
							source?.profile,
							(source?.width ?? session.video?.width) &&
								(source?.height ?? session.video?.height) &&
								`${source?.width ?? session.video?.width}x${source?.height ?? session.video?.height}`,
							fpsLabel(source?.fps),
							source?.pixFmt,
						]) || null,
				},
				{
					label: "Out",
					value: output
						? videoConverted
							? joined([
									`Converted to ${codecLabel(output.videoCodec) ?? "H264"}`,
									heightLabel(output.height),
									bitrateLabel(output.bitrate),
									output.burnSubtitle && "subtitles drawn in",
								])
							: output.videoAction === "copy"
								? "Copied as is"
								: null
						: null,
				},
				{
					label: "Decoded",
					value:
						local && local.width > 0
							? `${local.width}x${local.height}`
							: null,
				},
				{ label: "HDR", value: hdr ?? (session.video ? "SDR" : null) },
				{ label: "Tone map", value: toneMapping },
				{
					label: "Frames",
					value:
						local && local.decoded !== null
							? `${local.dropped ?? 0} dropped of ${local.decoded}`
							: null,
				},
			],
		},
		{
			name: "Audio",
			rows: [
				{
					label: "In",
					value: audio
						? joined([
								audioTrackLabel(audio, audioPosition),
								audio.default && "default",
							])
						: null,
				},
				{
					label: "Out",
					value:
						output && audioConverted
							? joined([
									`Converted to ${codecLabel(output.audioCodec) ?? "AAC"}`,
									channelLabel(output.audioChannels),
									bitrateLabel(output.audioBitrate),
								])
							: output?.audioAction === "copy"
								? "Copied as is"
								: null,
				},
			],
		},
		{
			name: "Network",
			rows: [
				{
					label: "Bitrate",
					value:
						joined([
							currentBitrate !== null &&
								`${bitrateLabel(currentBitrate)} now`,
							sourceBitrate &&
								`${bitrateLabel(sourceBitrate)} source`,
						]) || null,
				},
				{
					label: "Throughput",
					value:
						joined([
							latestThroughput === 0
								? "Idle, enough is buffered"
								: throughputLabel(latestThroughput),
							session.streamType === "hls" &&
								throughputLabel(segmentThroughput) &&
								`${throughputLabel(segmentThroughput)} last segment`,
							quality?.remote && "away from home",
						]) || "Measuring",
					chart: (
						<Sparkline
							values={history.throughput}
							color={SECTION_COLORS.Network}
							label="Throughput over the last minute"
							caption="Last minute"
							floor={currentBitrate ?? 1_000_000}
						/>
					),
				},
				{
					label: "Buffer",
					value: local
						? `${local.bufferSeconds.toFixed(1)} s ahead`
						: null,
					chart: (
						<Sparkline
							values={history.buffer}
							color={SECTION_COLORS.Playback}
							label="Buffer ahead over the last minute"
							caption="Last minute"
							floor={BUFFER_SCALE_FLOOR_S}
						/>
					),
				},
				{
					label: "HLS",
					value: hls
						? joined([
								hls.levelCount > 1 && hls.level !== null
									? `Rendition ${hls.level + 1} of ${hls.levelCount}${hls.levelHeight ? `, ${heightLabel(hls.levelHeight)}` : ""}`
									: "One rendition",
								hls.playingSegment !== null &&
									`segment ${hls.playingSegment}`,
								hls.loadedSegment !== null &&
									`loaded to ${hls.loadedSegment}`,
							])
						: null,
				},
			],
		},
		{
			name: "Server",
			rows: [
				{
					label: "Encoder",
					value: videoConverted
						? (stats?.encoder?.label ?? "Starting")
						: output
							? "None, the video is not converted"
							: null,
				},
				{ label: "Session", value: playSessionId },
			],
		},
	];

	return (
		<div
			className="absolute left-4 z-10 rounded-xl text-white shadow-2xl border border-white/10"
			style={{
				top,
				width: "min(560px, calc(100% - 32px))",
				maxHeight: `calc(100% - ${top + 16}px)`,
				overflowY: "auto",
				backgroundColor: "rgba(10, 12, 16, 0.8)",
				backdropFilter: "blur(8px)",
				transition: "top 300ms ease-out",
			}}
			role="region"
			aria-label="Playback stats"
			data-testid="stats-overlay"
		>
			<button
				type="button"
				onClick={onClose}
				className="absolute p-1 rounded hover:bg-white/20 transition cursor-pointer"
				style={{ top: 6, right: 6 }}
				aria-label="Close stats"
				title="Close stats"
			>
				<X className="w-4 h-4" />
			</button>
			<div className="px-3 py-2 space-y-2" style={{ paddingRight: 32 }}>
				{sections.map((section) => {
					const rows = section.rows.filter((row) => row.value);
					if (rows.length === 0) return null;
					return (
						<section key={section.name} aria-label={section.name}>
							<h3
								className="text-xs font-semibold uppercase tracking-wider"
								style={{
									color: SECTION_COLORS[section.name],
									fontSize: 10,
									marginBottom: 2,
								}}
							>
								{section.name}
							</h3>
							<dl
								className="grid gap-x-3 font-mono text-xs"
								style={{
									gridTemplateColumns: "76px 1fr",
									lineHeight: 1.55,
								}}
							>
								{rows.map((row) => (
									<div key={row.label} className="contents">
										<dt className="text-white/70 whitespace-nowrap">
											{row.label}
										</dt>
										<dd className="min-w-0 flex items-center gap-2">
											<span className="min-w-0 flex-1 break-words">
												{row.value}
											</span>
											{row.chart}
										</dd>
									</div>
								))}
							</dl>
						</section>
					);
				})}
			</div>
		</div>
	);
}
