// Frame step for a paused video. The target is the middle of the next or previous frame, so
// rounding in the decoder never lands on the frame it came from.

export const FALLBACK_FRAME_RATE = 24;

// Frames per second of a session's video, or the fallback when it is unknown.
export function frameRateOf(rate: number | null | undefined): number {
	return typeof rate === "number" && Number.isFinite(rate) && rate > 0
		? rate
		: FALLBACK_FRAME_RATE;
}

// The position one frame before or after the given one.
export function frameStepTarget(
	position: number,
	direction: 1 | -1,
	frameRate: number,
	duration?: number,
): number {
	const rate = frameRateOf(frameRate);
	// A small allowance keeps a position at the very start of a frame on that frame.
	const frame = Math.floor(position * rate + 1e-3);
	const target = (frame + direction + 0.5) / rate;
	const end =
		typeof duration === "number" && duration > 0
			? duration
			: Number.MAX_VALUE;
	return Math.min(Math.max(target, 0), end);
}

type FrameCallbackVideo = HTMLVideoElement & {
	requestVideoFrameCallback?: (
		callback: (now: number, metadata: { mediaTime: number }) => void,
	) => number;
};

// Moves a paused video one frame and calls onShown with the time of the frame on screen.
// Browsers with requestVideoFrameCallback report the frame they drew, others the target.
// Answers false when the video plays, since frame step only works while paused.
export function stepFrame(
	video: HTMLVideoElement,
	direction: 1 | -1,
	frameRate: number,
	onShown?: (mediaTime: number) => void,
): boolean {
	if (!video.paused) return false;
	const duration = Number.isFinite(video.duration)
		? video.duration
		: undefined;
	const target = frameStepTarget(
		video.currentTime,
		direction,
		frameRate,
		duration,
	);
	const frameVideo = video as FrameCallbackVideo;
	if (onShown && typeof frameVideo.requestVideoFrameCallback === "function")
		frameVideo.requestVideoFrameCallback((_, metadata) =>
			onShown(metadata.mediaTime),
		);
	video.currentTime = target;
	if (onShown && typeof frameVideo.requestVideoFrameCallback !== "function")
		onShown(target);
	return true;
}
