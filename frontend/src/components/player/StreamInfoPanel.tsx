"use client";

import { Info, X } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { PlaybackSession } from "@/lib/api/playback";
import QualityDetails from "./QualityDetails";
import type { AdaptiveState } from "./QualityMenu";
import {
	audioTrackLabel,
	METHOD_LABELS,
	qualityLabel,
	subtitleTrackLabel,
} from "@/lib/playback/labels";

interface StreamInfoPanelProps {
	session: PlaybackSession;
	maxHeight?: number;
	// The variants of an adaptive stream and the one playing.
	adaptive?: AdaptiveState | null;
	// How the showing subtitle is drawn, or null when none is showing.
	subtitleDrawing?: string | null;
	onClose: () => void;
	// False while the menu fades out after closing, so Escape and outside clicks pass to the player.
	open?: boolean;
}

const METHOD_BADGE_CLASS: Record<PlaybackSession["method"], string> = {
	direct: "bg-green-500/20 text-green-400 border-green-500/50",
	remux: "bg-primary/20 text-primary border-primary/50",
	audio: "bg-yellow-500/20 text-yellow-400 border-yellow-500/50",
	transcode: "bg-purple-500/20 text-purple-400 border-purple-500/50",
};

function InfoRow({ label, value }: { label: string; value: string | null }) {
	if (!value) return null;
	return (
		<div className="flex justify-between gap-4 py-1.5 text-sm">
			<span className="text-muted-foreground">{label}</span>
			<span className="text-right">{value}</span>
		</div>
	);
}

// How the server is delivering the stream and why.
export default function StreamInfoPanel({
	session,
	maxHeight,
	adaptive = null,
	subtitleDrawing = null,
	onClose,
	open = true,
}: StreamInfoPanelProps) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const method = METHOD_LABELS[session.method];
	const video = session.video;
	const audioPosition = session.audioTracks.findIndex(
		(track) => track.index === session.selectedAudioIndex,
	);
	const subtitlePosition = session.subtitleTracks.findIndex(
		(track) => track.index === session.selectedSubtitleIndex,
	);

	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				role="dialog"
				aria-label="Stream info"
				className="absolute right-4 w-80 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-4 space-y-3"
				style={{
					bottom: "var(--player-menu-bottom, 96px)",
					maxHeight:
						"calc(100% - var(--player-menu-bottom, 96px) - 16px)",
					overflowY: "auto",
				}}
			>
				<div className="flex items-center justify-between">
					<h2 className="font-semibold flex items-center gap-2">
						<Info className="w-4 h-4" />
						Stream info
					</h2>
					<button
						onClick={onClose}
						className="p-1 rounded hover:bg-muted transition cursor-pointer"
						aria-label="Close stream info"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<div>
					<span
						className={`inline-flex px-2 py-1 text-xs rounded border font-medium ${METHOD_BADGE_CLASS[session.method]}`}
					>
						{method.title}
					</span>
					<p className="text-sm text-muted-foreground mt-2">
						{method.description}
					</p>
				</div>
				{session.reasons.length > 0 && (
					<ul className="space-y-1 text-sm list-disc pl-5">
						{session.reasons.map((reason) => (
							<li key={reason}>{reason}</li>
						))}
					</ul>
				)}
				<div className="pt-2 border-t border-border divide-y divide-border">
					<InfoRow
						label="Delivery"
						value={
							session.streamType === "hls"
								? "Streamed in segments"
								: "Whole file"
						}
					/>
					{video && (
						<InfoRow
							label="Video"
							value={[
								video.codec?.toUpperCase(),
								video.width && video.height
									? `${video.width}x${video.height}`
									: null,
								video.hdrType,
							]
								.filter(Boolean)
								.join(" · ")}
						/>
					)}
					<InfoRow
						label="Quality limit"
						value={maxHeight ? qualityLabel(maxHeight) : null}
					/>
					<InfoRow
						label="Audio"
						value={
							audioPosition >= 0
								? audioTrackLabel(
										session.audioTracks[audioPosition],
										audioPosition,
									)
								: null
						}
					/>
					<InfoRow
						label="Subtitles"
						value={
							subtitlePosition >= 0
								? subtitleTrackLabel(
										session.subtitleTracks[
											subtitlePosition
										],
										subtitlePosition,
									)
								: null
						}
					/>
					<InfoRow label="Subtitle drawing" value={subtitleDrawing} />
				</div>
				{session.quality && (
					<div className="pt-2 border-t border-border">
						<QualityDetails
							quality={session.quality}
							levels={adaptive?.levels}
							currentLevel={adaptive?.currentLevel}
							pinned={adaptive?.pinnedLevel != null}
						/>
					</div>
				)}
			</div>
		</div>
	);
}
