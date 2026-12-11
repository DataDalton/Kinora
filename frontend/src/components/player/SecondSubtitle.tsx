"use client";

import { useEffect, useState, type RefObject } from "react";
import { adjustCues } from "@/lib/playback/subtitles/cueTiming";

interface SecondSubtitleProps {
	videoRef: RefObject<HTMLVideoElement | null>;
	// The track element id of the second subtitle, such as sub-3, or null when it is off.
	trackId: string | null;
	// The track's saved delay in milliseconds.
	offsetMs: number;
	// Changes with every play session, whose track elements are new.
	sessionKey: string | null;
	// Space the top bar takes while the controls show, so the line sits below it.
	topInset?: number;
}

// The character references WebVTT cue text may carry.
const CUE_ENTITIES: Record<string, string> = {
	amp: "&",
	lt: "<",
	gt: ">",
	nbsp: " ",
	lrm: "‎",
	rlm: "‏",
};

// Cue text without its tags and with its character references read, as plain text.
export function plainCueText(raw: string): string {
	return raw
		.replace(/<[^>]*>/g, "")
		.replace(
			/&(amp|lt|gt|nbsp|lrm|rlm);/g,
			(_match, name: string) => CUE_ENTITIES[name],
		);
}

// The text of the WebVTT track's current cues, one entry per line, without markup.
function cueLines(track: TextTrack): string[] {
	const active = track.activeCues;
	if (!active) return [];
	const lines: string[] = [];
	for (let index = 0; index < active.length; index++) {
		const cue = active[index] as TextTrackCue & { text?: string };
		const text = plainCueText(cue.text ?? "");
		for (const line of text.split("\n")) if (line.trim()) lines.push(line);
	}
	return lines;
}

// Pixels between the top of the picture and the line.
const PICTURE_GAP = 12;

// A second subtitle along the top of the picture, for language learners. The browser keeps its
// track hidden and this overlay shows the current cue, so both tracks read at the same time.
export default function SecondSubtitle({
	videoRef,
	trackId,
	offsetMs,
	sessionKey,
	topInset = 0,
}: SecondSubtitleProps) {
	// The current cue lines with the top edge of the picture inside the video element, which
	// lies below the bars of a letterboxed video.
	const [lines, setLines] = useState<{
		key: string;
		text: string[];
		pictureTop: number;
	}>({
		key: "",
		text: [],
		pictureTop: 0,
	});
	const currentKey = `${sessionKey}:${trackId}`;

	useEffect(() => {
		const video = videoRef.current;
		if (!video?.textTracks || trackId === null) return;
		let track: TextTrack | null = null;
		// Cue changes and, since a track that loads after its first cue began may never send
		// one, every time update. Equal text keeps the state as it is.
		const update = () => {
			const text = track ? cueLines(track) : [];
			const pictureTop =
				video.videoWidth > 0 && video.clientWidth > 0
					? Math.max(
							0,
							(video.clientHeight -
								(video.clientWidth * video.videoHeight) /
									video.videoWidth) /
								2,
						)
					: 0;
			setLines((current) =>
				current.key === currentKey &&
				current.pictureTop === pictureTop &&
				current.text.join("|") === text.join("|")
					? current
					: { key: currentKey, text, pictureTop },
			);
		};
		const shift = () => {
			if (track)
				adjustCues(track, {
					offsetSeconds: offsetMs / 1000,
					line: null,
				});
		};
		const attach = () => {
			if (track) return;
			for (let index = 0; index < video.textTracks.length; index++) {
				if (video.textTracks[index].id === trackId)
					track = video.textTracks[index];
			}
			if (!track) return;
			if (track.mode === "disabled") track.mode = "hidden";
			track.addEventListener("cuechange", update);
			shift();
		};
		attach();
		const element = video.querySelector(`track[id="${trackId}"]`);
		element?.addEventListener("load", shift);
		video.addEventListener("timeupdate", update);
		video.textTracks.addEventListener?.("addtrack", attach);
		return () => {
			track?.removeEventListener("cuechange", update);
			video.removeEventListener("timeupdate", update);
			element?.removeEventListener("load", shift);
			video.textTracks.removeEventListener?.("addtrack", attach);
		};
	}, [videoRef, trackId, offsetMs, currentKey]);

	const shown = lines.key === currentKey ? lines.text : [];
	const top = Math.max(lines.pictureTop + PICTURE_GAP, topInset, PICTURE_GAP);
	if (trackId === null || shown.length === 0) return null;
	return (
		<div
			className="absolute left-0 right-0 flex justify-center px-4 pointer-events-none"
			style={{ top }}
			data-testid="second-subtitle"
			aria-live="off"
		>
			<p
				className="px-3 py-1 rounded-lg bg-black/60 text-white text-center font-medium"
				style={{
					fontSize: "clamp(14px, 2.6vw, 30px)",
					lineHeight: 1.3,
				}}
			>
				{shown.map((line, index) => (
					<span key={index} className="block">
						{line}
					</span>
				))}
			</p>
		</div>
	);
}
