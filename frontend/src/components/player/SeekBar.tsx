"use client";

import { useEffect, useRef, useState, type PointerEvent } from "react";
import type { PlaybackChapter, PlaybackThumbnails } from "@/lib/api/playback";
import { thumbnailTileAt } from "@/lib/playback/markers";
import { clamp, formatTimecode } from "@/lib/playback/time";

interface SeekBarProps {
	currentTime: number;
	duration: number;
	// End of the buffered range around the current position, in seconds.
	bufferedEnd: number;
	chapters?: PlaybackChapter[];
	// Sprite sheets for the picture preview above the bar.
	thumbnails?: PlaybackThumbnails | null;
	onSeek: (seconds: number) => void;
	// Reports when a drag starts and ends, so the controls stay visible during it.
	onScrubChange?: (scrubbing: boolean) => void;
	// Previews of pictures after this time are blurred, so an unwatched episode shows no spoilers.
	hidePreviewsAfter?: number | null;
}

const TRACK_COLOR = "rgba(255, 255, 255, 0.25)";
const BUFFERED_COLOR = "rgba(255, 255, 255, 0.45)";

// Width of the hover time label, used to keep it inside the bar.
const LABEL_HALF_WIDTH = 28;
// Widest picture preview. Larger tiles are scaled down to it.
const PREVIEW_MAX_WIDTH = 240;
// Blur of a preview hidden to avoid spoilers.
const SPOILER_BLUR = "blur(14px)";
// A position change larger than this between renders is a seek from keys or a remote.
const JUMP_SECONDS = 2;
// Time the preview stays after a seek from keys or a remote.
const JUMP_PREVIEW_MS = 1200;

function chapterTitleAt(chapters: PlaybackChapter[], time: number) {
	return (
		chapters.find((item) => time >= item.start && time < item.end)?.title ??
		null
	);
}

// The picture of the sprite tile for a time, scaled to at most PREVIEW_MAX_WIDTH.
function ThumbnailPreview({
	thumbnails,
	time,
	hidden = false,
}: {
	thumbnails: PlaybackThumbnails;
	time: number;
	hidden?: boolean;
}) {
	const tile = thumbnailTileAt(thumbnails, time);
	if (!tile) return null;
	const scale = Math.min(1, PREVIEW_MAX_WIDTH / tile.width);
	return (
		<div
			data-testid="seek-thumbnail"
			data-hidden={hidden ? "" : undefined}
			className="rounded border border-white/20 shadow-lg bg-black/80"
			style={{
				filter: hidden ? SPOILER_BLUR : undefined,
				width: tile.width * scale,
				height: tile.height * scale,
				backgroundImage: `url(${JSON.stringify(tile.url)})`,
				backgroundRepeat: "no-repeat",
				backgroundSize: `${thumbnails.columns * thumbnails.tileWidth * scale}px ${thumbnails.rows * thumbnails.tileHeight * scale}px`,
				backgroundPosition: `${-tile.x * scale}px ${-tile.y * scale}px`,
			}}
		/>
	);
}

// Seek bar with the played part, the buffered part, chapter marks and the time under the
// pointer, with the picture there when sprite sheets exist. Dragging by mouse or touch
// previews the position and seeks on release. A seek from keys or a remote shows the
// picture of the new position for a moment.
export default function SeekBar({
	currentTime,
	duration,
	bufferedEnd,
	chapters = [],
	thumbnails = null,
	onSeek,
	onScrubChange,
	hidePreviewsAfter = null,
}: SeekBarProps) {
	const trackRef = useRef<HTMLDivElement>(null);
	const [hover, setHover] = useState<{
		x: number;
		time: number;
		width: number;
	} | null>(null);
	const [dragTime, setDragTime] = useState<number | null>(null);
	const [jumpTime, setJumpTime] = useState<number | null>(null);
	const [lastTime, setLastTime] = useState(currentTime);

	const hasThumbnails = !!thumbnails && thumbnails.sheets.length > 0;
	if (lastTime !== currentTime) {
		setLastTime(currentTime);
		if (
			hasThumbnails &&
			dragTime === null &&
			lastTime > 0 &&
			Math.abs(currentTime - lastTime) > JUMP_SECONDS
		)
			setJumpTime(currentTime);
	}

	useEffect(() => {
		if (jumpTime === null) return;
		const timer = window.setTimeout(
			() => setJumpTime(null),
			JUMP_PREVIEW_MS,
		);
		return () => window.clearTimeout(timer);
	}, [jumpTime]);

	const timeAt = (clientX: number) => {
		const rect = trackRef.current?.getBoundingClientRect();
		if (!rect || rect.width === 0 || duration <= 0) return null;
		const x = clamp(clientX - rect.left, 0, rect.width);
		return { x, time: (x / rect.width) * duration, width: rect.width };
	};

	const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
		const point = timeAt(event.clientX);
		if (!point) return;
		event.currentTarget.setPointerCapture?.(event.pointerId);
		setHover(point);
		setDragTime(point.time);
		setJumpTime(null);
		onScrubChange?.(true);
	};

	const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
		const point = timeAt(event.clientX);
		if (!point) return;
		setHover(point);
		if (dragTime !== null) setDragTime(point.time);
	};

	const handlePointerUp = (event: PointerEvent<HTMLDivElement>) => {
		if (dragTime === null) return;
		const point = timeAt(event.clientX);
		const target = point ? point.time : dragTime;
		setDragTime(null);
		if (event.pointerType === "touch") setHover(null);
		onScrubChange?.(false);
		onSeek(target);
	};

	const shownTime = dragTime ?? currentTime;
	const playedPercent =
		duration > 0 ? clamp((shownTime / duration) * 100, 0, 100) : 0;
	const bufferedPercent =
		duration > 0 ? clamp((bufferedEnd / duration) * 100, 0, 100) : 0;

	const pointerTime = dragTime ?? hover?.time ?? null;
	const previewTime = pointerTime ?? jumpTime;
	const previewTile =
		previewTime !== null && hasThumbnails
			? thumbnailTileAt(thumbnails, previewTime)
			: null;
	const halfWidth = previewTile
		? Math.max(
				LABEL_HALF_WIDTH,
				(Math.min(PREVIEW_MAX_WIDTH, previewTile.width) + 8) / 2,
			)
		: LABEL_HALF_WIDTH;
	// Pointer previews sit under the pointer, others over their place on the bar. Both
	// stay inside the bar.
	const previewLeft =
		pointerTime !== null && hover
			? `${clamp(hover.x, halfWidth, Math.max(halfWidth, hover.width - halfWidth))}px`
			: previewTime !== null && duration > 0
				? `clamp(${halfWidth}px, ${(previewTime / duration) * 100}%, calc(100% - ${halfWidth}px))`
				: "0px";
	const previewChapter =
		previewTime !== null ? chapterTitleAt(chapters, previewTime) : null;

	return (
		<div
			ref={trackRef}
			role="slider"
			aria-label="Seek"
			aria-valuemin={0}
			aria-valuemax={Math.round(duration)}
			aria-valuenow={Math.round(shownTime)}
			aria-valuetext={`${formatTimecode(shownTime)} of ${formatTimecode(duration)}`}
			tabIndex={-1}
			className="group relative w-full py-2 cursor-pointer"
			style={{ touchAction: "none" }}
			onPointerDown={handlePointerDown}
			onPointerMove={handlePointerMove}
			onPointerUp={handlePointerUp}
			onPointerCancel={handlePointerUp}
			onPointerLeave={() => setHover(null)}
		>
			<div
				className="relative h-1.5 w-full rounded-full overflow-hidden"
				style={{ backgroundColor: TRACK_COLOR }}
			>
				<div
					className="absolute top-0 bottom-0 left-0"
					style={{
						width: `${bufferedPercent}%`,
						backgroundColor: BUFFERED_COLOR,
					}}
				/>
				<div
					className="absolute top-0 bottom-0 left-0 bg-primary"
					style={{ width: `${playedPercent}%` }}
				/>
				{duration > 0 &&
					chapters
						.filter((chapter) => chapter.start > 0)
						.map((chapter) => (
							<div
								key={chapter.start}
								data-testid="chapter-mark"
								title={chapter.title ?? undefined}
								className="absolute top-0 bottom-0"
								style={{
									left: `${(chapter.start / duration) * 100}%`,
									width: 2,
									backgroundColor: "#000",
								}}
							/>
						))}
			</div>
			<div
				className={`absolute rounded-full bg-primary shadow-lg w-3 h-3 transition ${dragTime !== null ? "" : "opacity-0 group-hover:opacity-100"}`}
				style={{
					left: `calc(${playedPercent}% - 6px)`,
					top: "50%",
					marginTop: -6,
				}}
			/>
			{previewTime !== null && duration > 0 && (
				<div
					className="absolute flex flex-col items-center gap-1 pointer-events-none"
					style={{
						left: previewLeft,
						bottom: "100%",
						transform: "translateX(-50%)",
						marginBottom: 4,
					}}
				>
					{previewTile && thumbnails && (
						<ThumbnailPreview
							thumbnails={thumbnails}
							time={previewTime}
							hidden={
								hidePreviewsAfter !== null &&
								previewTime > hidePreviewsAfter + JUMP_SECONDS
							}
						/>
					)}
					<div className="px-2 py-1 rounded bg-black/80 text-white text-xs font-mono whitespace-nowrap">
						{formatTimecode(previewTime)}
						{previewChapter ? (
							<span className="ml-2">{previewChapter}</span>
						) : null}
					</div>
				</div>
			)}
		</div>
	);
}
