import { Pause, Play } from "lucide-react";

// The solid play or pause glyph every player uses. Both are filled with the stroke kept, so
// the corners stay round, and the pause bars sit on the same height as the triangle, so a
// toggle swaps the two without a jump in size or weight.
export default function PlayPauseIcon({
	playing,
	className = "w-6 h-6",
}: {
	// True while playing, which shows the pause glyph.
	playing: boolean;
	className?: string;
}) {
	return playing ? (
		<Pause
			className={className}
			fill="currentColor"
			strokeWidth={1.5}
			aria-hidden="true"
			data-icon="pause"
		/>
	) : (
		<Play
			className={className}
			fill="currentColor"
			strokeWidth={1.5}
			aria-hidden="true"
			data-icon="play"
		/>
	);
}
