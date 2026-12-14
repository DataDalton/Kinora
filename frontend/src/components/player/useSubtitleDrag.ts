"use client";

import {
	useRef,
	useState,
	type PointerEvent as ReactPointerEvent,
	type RefObject,
} from "react";
import {
	SUBTITLE_HORIZONTAL_PERCENT_MAX,
	SUBTITLE_POSITION_PERCENT_MAX,
	type SubtitleStyle,
} from "@/lib/api/subtitles";
import {
	cueBottomPx,
	draggedHorizontal,
	draggedPercent,
	inSubtitleBand,
	SUBTITLE_DRAG_START_PX,
} from "@/lib/playback/subtitles/drag";
import {
	CUE_LINE_HEIGHT,
	cueFontPixels,
	horizontalPercentOf,
	positionPercentOf,
} from "@/lib/playback/subtitles/style";

// A click that follows the end of a drag within this many milliseconds belongs to the drag.
const DRAG_CLICK_MS = 400;

interface DragState {
	pointerId: number;
	startX: number;
	startY: number;
	startPercent: number;
	startHorizontal: number;
	moved: boolean;
}

// Whether a text subtitle is on screen right now.
function cueShowing(video: HTMLVideoElement): boolean {
	for (let index = 0; index < (video.textTracks?.length ?? 0); index++) {
		const track = video.textTracks[index];
		if (track.mode === "showing" && (track.activeCues?.length ?? 0) > 0)
			return true;
	}
	return false;
}

// Dragging the text subtitles around on the picture. A press on a showing subtitle
// that then moves becomes a drag, and the subtitles follow the pointer until it lifts.
export function useSubtitleDrag({
	videoRef,
	enabled,
	style,
	clearancePx,
	onPlace,
}: {
	videoRef: RefObject<HTMLVideoElement | null>;
	// True while text subtitles that the style places are showing.
	enabled: boolean;
	style: SubtitleStyle;
	// Height of the controls the cues are lifted above, zero while they are hidden.
	clearancePx: number;
	// Called with the height above the bottom and the place across, null when centered.
	onPlace: (
		positionPercent: number,
		horizontalPercent: number | null,
	) => void;
}) {
	const dragRef = useRef<DragState | null>(null);
	const endedAtRef = useRef(0);
	const [dragPlace, setDragPlace] = useState<{
		positionPercent: number;
		horizontalPercent: number | null;
	} | null>(null);
	const [over, setOver] = useState(false);

	const onSubtitles = (event: ReactPointerEvent<HTMLElement>) => {
		const video = videoRef.current;
		if (!enabled || !video || !cueShowing(video)) return false;
		const box = video.getBoundingClientRect();
		const linePx =
			cueFontPixels(style.size, window.innerHeight, style.sizePercent) *
			CUE_LINE_HEIGHT;
		return inSubtitleBand(
			{ x: event.clientX, y: event.clientY },
			box,
			cueBottomPx(positionPercentOf(style), box.height, clearancePx),
			linePx,
			horizontalPercentOf(style),
		);
	};

	// Notes a press that may become a drag. True when it landed on the subtitles.
	const begin = (event: ReactPointerEvent<HTMLElement>) => {
		if (event.button !== 0 || !onSubtitles(event)) return false;
		dragRef.current = {
			pointerId: event.pointerId,
			startX: event.clientX,
			startY: event.clientY,
			startPercent: positionPercentOf(style),
			startHorizontal: horizontalPercentOf(style),
			moved: false,
		};
		event.currentTarget.setPointerCapture?.(event.pointerId);
		return true;
	};

	// Follows the pointer. True while a drag is moving the subtitles.
	const move = (event: ReactPointerEvent<HTMLElement>) => {
		const drag = dragRef.current;
		if (!drag || drag.pointerId !== event.pointerId) {
			if (event.pointerType === "mouse") setOver(onSubtitles(event));
			return false;
		}
		const movedUp = drag.startY - event.clientY;
		const movedRight = event.clientX - drag.startX;
		if (
			!drag.moved &&
			Math.hypot(movedUp, movedRight) < SUBTITLE_DRAG_START_PX
		)
			return false;
		drag.moved = true;
		const box = videoRef.current?.getBoundingClientRect();
		const place = {
			positionPercent: draggedPercent(
				drag.startPercent,
				movedUp,
				box?.height ?? 0,
				SUBTITLE_POSITION_PERCENT_MAX,
			),
			horizontalPercent: draggedHorizontal(
				drag.startHorizontal,
				movedRight,
				box?.width ?? 0,
				SUBTITLE_HORIZONTAL_PERCENT_MAX,
			),
		};
		setDragPlace(place);
		onPlace(place.positionPercent, place.horizontalPercent);
		return true;
	};

	// Ends the press. True when it was a drag, in which case it is not a click or a tap.
	const end = (event: ReactPointerEvent<HTMLElement>) => {
		const drag = dragRef.current;
		if (!drag || drag.pointerId !== event.pointerId) return false;
		dragRef.current = null;
		event.currentTarget.releasePointerCapture?.(event.pointerId);
		setDragPlace(null);
		if (drag.moved) endedAtRef.current = Date.now();
		return drag.moved;
	};

	// Whether a click is the tail of a drag that just ended.
	const swallowsClick = () => Date.now() - endedAtRef.current < DRAG_CLICK_MS;

	return { begin, move, end, swallowsClick, dragPlace, over };
}
