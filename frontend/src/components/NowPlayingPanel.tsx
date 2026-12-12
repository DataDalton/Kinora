"use client";

import { useEffect, useState } from "react";
import Image from "next/image";
import { useQueryClient } from "@tanstack/react-query";
import {
	ArrowRight,
	AudioLines,
	Cpu,
	Film,
	Gauge,
	Globe,
	Home,
	Loader2,
	MonitorPlay,
	MonitorSmartphone,
	Pause,
	Square,
	User,
	Users,
	Wifi,
	type LucideIcon,
} from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { METHOD_LABELS } from "@/lib/playback/labels";
import { formatTimecode } from "@/lib/playback/time";
import {
	currentPosition,
	formatBitrate,
	stopPlayback,
	type ActivitySession,
	type PlaybackActivity,
	playbackActivityQueryKey,
} from "@/lib/playbackActivity";

const CODEC_NAMES: Record<string, string> = {
	h264: "H.264",
	hevc: "HEVC",
	av1: "AV1",
	vp9: "VP9",
	aac: "AAC",
	ac3: "AC-3",
	eac3: "E-AC-3",
	truehd: "TrueHD",
	dts: "DTS",
	flac: "FLAC",
	opus: "Opus",
	mp3: "MP3",
};

// Account name followed by the viewer profile, leaving out a profile named the same as the account.
export function viewerName(
	username: string | null | undefined,
	profileName: string | null | undefined,
	missing: string,
): string {
	const account = username ?? missing;
	if (!profileName) return account;
	if (
		username &&
		profileName.trim().toLowerCase() === username.trim().toLowerCase()
	) {
		return account;
	}
	return `${account}, ${profileName}`;
}

export function codecName(codec: string | null | undefined): string {
	if (!codec) return "unknown";
	return CODEC_NAMES[codec.toLowerCase()] ?? codec.toUpperCase();
}

export function methodTitle(method: string): string {
	return METHOD_LABELS[method as keyof typeof METHOD_LABELS]?.title ?? method;
}

// Badge colours of each play method, from the lightest work for the server to the heaviest.
const METHOD_CLASSES: Record<string, string> = {
	direct: "bg-green-500/20 text-green-500",
	remux: "bg-blue-500/20 text-blue-500",
	audio: "bg-yellow-500/20 text-yellow-500",
	transcode: "bg-orange-500/20 text-orange-500",
};

export function methodClass(method: string): string {
	return METHOD_CLASSES[method] ?? "bg-muted";
}

// Colour of each method's bar in the session card's left edge.
const METHOD_EDGES: Record<string, string> = {
	direct: "bg-green-500",
	remux: "bg-blue-500",
	audio: "bg-yellow-500",
	transcode: "bg-orange-500",
};

// The source and the delivered form of one stream, shown as "from" and "to" columns.
interface StreamLine {
	input: string;
	output: string | null;
}

export function videoLine(session: ActivitySession): StreamLine | null {
	const video = session.video;
	if (!video) return null;
	const source = video.source;
	const input = [
		codecName(source.codec),
		source.width && source.height
			? `${source.width}x${source.height}`
			: null,
		source.hdrType,
	]
		.filter(Boolean)
		.join(" ");
	if (video.action !== "convert") return { input, output: null };
	const output = [
		codecName(video.codec),
		video.height ? `${video.height}p` : null,
		video.bitrate ? formatBitrate(video.bitrate) : null,
		video.toneMap ? "tone mapped to SDR" : null,
		video.burnSubtitle ? "subtitles burned in" : null,
	]
		.filter(Boolean)
		.join(" ");
	return { input, output };
}

export function audioLine(session: ActivitySession): StreamLine {
	const audio = session.audio;
	const source = audio.source;
	const input = source
		? [
				codecName(source.codec),
				source.channels ? `${source.channels} ch` : null,
				source.language,
			]
				.filter(Boolean)
				.join(" ")
		: "none";
	if (audio.action !== "convert") return { input, output: null };
	const output = [
		codecName(audio.codec),
		audio.channels ? `${audio.channels} ch` : null,
		audio.bitrate ? formatBitrate(audio.bitrate) : null,
	]
		.filter(Boolean)
		.join(" ");
	return { input, output };
}

function encoderLabel(session: ActivitySession): string {
	const live = session.live;
	if (!live || !live.encoder) {
		return session.video?.action === "convert" ? "waiting" : "none";
	}
	return live.encoder === "gpu" ? "GPU" : "CPU";
}

function ffmpegLabel(state: string | null | undefined): string {
	if (state === "converting") return "converting";
	if (state === "paused") return "paused, far enough ahead";
	if (state === "done") return "finished";
	if (state === "idle") return "not running";
	return "not used";
}

function StopDialog({
	session,
	onClose,
}: {
	session: ActivitySession;
	onClose: () => void;
}) {
	const [message, setMessage] = useState("");
	const [pending, setPending] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const queryClient = useQueryClient();
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		disabled: pending,
	});
	const submit = async () => {
		setPending(true);
		setError(null);
		try {
			await stopPlayback(session.playSessionId, message);
			queryClient.invalidateQueries({
				queryKey: playbackActivityQueryKey,
			});
			onClose();
		} catch (failure) {
			const detail = (
				failure as { response?: { data?: { detail?: string } } }
			)?.response?.data?.detail;
			setError(detail ?? "The playback could not be stopped.");
			setPending(false);
		}
	};
	return (
		<div
			className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
			{...backdropProps}
		>
			<div className="bg-card rounded-lg max-w-md w-full border border-border max-h-[90vh] overflow-y-auto">
				<div className="p-6">
					<h2 className="text-xl font-bold mb-2">Stop playback</h2>
					<p className="text-muted-foreground mb-4">
						Stops {session.media.title} for{" "}
						{session.user.username ?? "this viewer"}. The player
						shows the message below.
					</p>
					<textarea
						value={message}
						onChange={(event) => setMessage(event.target.value)}
						placeholder="An administrator stopped this playback."
						maxLength={500}
						className="w-full px-3 py-2 border border-border rounded-lg bg-background mb-4"
						rows={3}
					/>
					{error && (
						<p className="text-sm text-destructive mb-4">{error}</p>
					)}
					<div className="flex gap-3">
						<button
							onClick={onClose}
							disabled={pending}
							className="flex-1 px-4 py-2 border border-border rounded-lg hover:bg-accent transition cursor-pointer"
						>
							Cancel
						</button>
						<button
							onClick={submit}
							disabled={pending}
							className="flex-1 px-4 py-2 bg-destructive text-destructive-foreground rounded-lg hover:bg-destructive/90 transition flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed"
						>
							{pending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Square className="w-4 h-4" />
							)}
							Stop
						</button>
					</div>
				</div>
			</div>
		</div>
	);
}

// Seconds since the epoch, moving once a second so positions count up between reads.
export function useNowSeconds(): number {
	const [now, setNow] = useState(() => Date.now() / 1000);
	useEffect(() => {
		const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000);
		return () => window.clearInterval(timer);
	}, []);
	return now;
}

// One stream of a session, its source on the left and what the viewer receives on the right.
function StreamRow({
	icon: Icon,
	label,
	line,
}: {
	icon: LucideIcon;
	label: string;
	line: StreamLine;
}) {
	return (
		<div className="flex items-start gap-2 text-sm min-w-0">
			<Icon className="w-4 h-4 text-muted-foreground mt-0.5 shrink-0" />
			<span className="text-muted-foreground w-12 shrink-0">{label}</span>
			<span className="min-w-0 flex flex-wrap items-center gap-x-2">
				<span>{line.input}</span>
				{line.output ? (
					<>
						<ArrowRight className="w-3 h-3 text-orange-500 shrink-0" />
						<span className="font-medium">{line.output}</span>
					</>
				) : (
					<span className="text-muted-foreground">copied</span>
				)}
			</span>
		</div>
	);
}

// A small labelled figure of the live stream, such as the bandwidth or the encoder.
function SessionFigure({
	icon: Icon,
	label,
	value,
}: {
	icon: LucideIcon;
	label: string;
	value: string;
}) {
	return (
		<div className="flex items-center gap-2 min-w-0 px-3 py-2 rounded-lg bg-muted">
			<Icon className="w-4 h-4 text-muted-foreground shrink-0" />
			<div className="min-w-0">
				<div className="text-xs text-muted-foreground">{label}</div>
				<div className="text-sm font-medium">{value}</div>
			</div>
		</div>
	);
}

function SessionCard({
	session,
	now,
	onStop,
}: {
	session: ActivitySession;
	now: number;
	onStop: () => void;
}) {
	const position = currentPosition(session, now);
	const duration = session.duration ?? 0;
	const live = session.live;
	const video = videoLine(session);
	const bandwidth =
		live?.bytesPerSecond !== null && live?.bytesPerSecond !== undefined
			? formatBitrate(live.bytesPerSecond * 8)
			: "measuring";
	const percent =
		duration > 0 && position !== null
			? Math.min(100, (100 * position) / duration)
			: 0;
	const backdrop = session.media.backdropUrl ?? session.media.posterUrl;
	const device =
		[session.device.name, session.device.browser]
			.filter(Boolean)
			.join(", ") || "Unknown device";
	return (
		<div className="relative overflow-hidden bg-card text-card-foreground rounded-lg shadow border border-border">
			{backdrop && (
				<Image
					src={backdrop}
					alt=""
					fill
					unoptimized
					sizes="50vw"
					className="object-cover opacity-20"
				/>
			)}
			<div className="absolute inset-0 bg-linear-to-r from-card via-card/90 to-card/60" />
			<div
				className={`absolute left-0 top-0 bottom-0 w-1 ${METHOD_EDGES[session.method] ?? "bg-primary"}`}
			/>
			<div className="relative p-4 pl-5 flex gap-4">
				<div className="relative w-20 aspect-2/3 rounded-lg overflow-hidden shrink-0 bg-muted hidden sm:block">
					{session.media.posterUrl ? (
						<Image
							src={session.media.posterUrl}
							alt={session.media.title}
							fill
							unoptimized
							sizes="80px"
							className="object-cover"
						/>
					) : (
						<div className="absolute inset-0 flex items-center justify-center">
							<Film className="w-8 h-8 text-muted-foreground" />
						</div>
					)}
				</div>
				<div className="flex-1 min-w-0">
					<div className="flex flex-wrap justify-between items-start gap-x-3 gap-y-1">
						<div className="max-w-full">
							<h3 className="font-semibold text-lg truncate">
								{session.media.title}
							</h3>
							{session.media.subtitle && (
								<p className="text-sm text-muted-foreground truncate">
									{session.media.subtitle}
								</p>
							)}
						</div>
						<div className="flex items-center gap-2 shrink-0">
							<span
								className={`px-2 py-0.5 text-xs font-medium rounded ${methodClass(session.method)}`}
							>
								{methodTitle(session.method)}
							</span>
							<button
								onClick={onStop}
								className="px-3 py-1 text-sm bg-destructive text-destructive-foreground rounded-lg hover:bg-destructive/90 transition flex items-center gap-1 cursor-pointer"
							>
								<Square className="w-3 h-3" />
								Stop
							</button>
						</div>
					</div>
					<div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground mt-2">
						<span className="flex items-center gap-1">
							<User className="w-4 h-4" />
							{viewerName(
								session.user.username,
								session.profile.name,
								"Unknown account",
							)}
						</span>
						<span className="flex items-center gap-1 min-w-0">
							<MonitorSmartphone className="w-4 h-4 shrink-0" />
							<span className="truncate">{device}</span>
						</span>
						{session.remote === true && (
							<span className="flex items-center gap-1 px-2 py-0.5 bg-purple-500/20 text-purple-500 rounded">
								<Globe className="w-3 h-3" />
								Remote
							</span>
						)}
						{session.remote === false && (
							<span className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded">
								<Home className="w-3 h-3" />
								Local
							</span>
						)}
					</div>
					{session.reasons.length > 0 && (
						<ul className="text-xs text-orange-500 mt-2 list-disc pl-5">
							{session.reasons.map((reason) => (
								<li key={reason}>{reason}</li>
							))}
						</ul>
					)}
					<div className="space-y-1 mt-3">
						{video && (
							<StreamRow icon={Film} label="Video" line={video} />
						)}
						<StreamRow
							icon={AudioLines}
							label="Audio"
							line={audioLine(session)}
						/>
					</div>
					<div className="grid gap-2 mt-3" style={FIGURE_GRID_STYLE}>
						<SessionFigure
							icon={Wifi}
							label="Bandwidth"
							value={bandwidth}
						/>
						<SessionFigure
							icon={Gauge}
							label="Quality"
							value={
								session.rung?.height
									? `${session.rung.height}p${session.rung.bitrate ? `, ${formatBitrate(session.rung.bitrate)}` : ""}`
									: "Original"
							}
						/>
						<SessionFigure
							icon={Cpu}
							label="Encoder"
							value={`${encoderLabel(session)}${live?.ffmpeg ? `, ${ffmpegLabel(live.ffmpeg)}` : ""}`}
						/>
						<SessionFigure
							icon={Users}
							label="Stream"
							value={
								live && live.sharedWith > 1
									? `shared by ${live.sharedWith} viewers`
									: "one viewer"
							}
						/>
					</div>
					<div className="flex items-center gap-4 mt-3">
						<div className="flex-1 bg-secondary rounded-full h-2">
							<div
								className={`h-2 rounded-full transition-all ${session.paused ? "bg-muted-foreground" : "bg-primary"}`}
								style={{ width: `${percent}%` }}
							/>
						</div>
						<span className="text-sm font-medium text-right flex items-center gap-1">
							{session.paused && (
								<Pause className="w-3 h-3 text-muted-foreground" />
							)}
							{formatTimecode(position)} of{" "}
							{formatTimecode(duration)}
							{session.paused ? ", paused" : ""}
						</span>
					</div>
				</div>
			</div>
		</div>
	);
}

// Stream figures sit four to a row on a wide card and two on a phone.
const FIGURE_GRID_STYLE = {
	gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 9rem), 1fr))",
};

// Session cards fit as many columns as the page width allows, one on a phone.
const SESSION_GRID_STYLE = {
	gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 36rem), 1fr))",
};

// Every live play session as a card, with a stop control that sends the viewer a message.
export default function NowPlayingPanel({
	activity,
	isLoading,
	isError,
}: {
	activity: PlaybackActivity | null;
	isLoading: boolean;
	isError: boolean;
}) {
	const now = useNowSeconds();
	const [stopping, setStopping] = useState<ActivitySession | null>(null);

	let body;
	if (isLoading) {
		body = (
			<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-6 flex items-center gap-2 text-muted-foreground">
				<Loader2 className="w-5 h-5 animate-spin" />
				Loading what is playing
			</div>
		);
	} else if (isError || !activity) {
		body = (
			<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-6 text-muted-foreground">
				The list of playing sessions could not be loaded.
			</div>
		);
	} else if (activity.sessions.length === 0) {
		// The Watching now tile above already says nothing is playing and counts the sessions.
		return null;
	} else {
		body = (
			<div className="grid gap-4" style={SESSION_GRID_STYLE}>
				{activity.sessions.map((session) => (
					<SessionCard
						key={session.playSessionId}
						session={session}
						now={now}
						onStop={() => setStopping(session)}
					/>
				))}
			</div>
		);
	}
	return (
		<section id="now-playing">
			<h2 className="text-xl font-bold mb-3 flex items-center gap-2">
				<MonitorPlay className="w-5 h-5 text-primary" />
				Playing now
			</h2>
			{body}
			{stopping && (
				<StopDialog
					session={stopping}
					onClose={() => setStopping(null)}
				/>
			)}
		</section>
	);
}
