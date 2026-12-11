"use client";

import { useEffect, useState } from "react";
import { Users } from "lucide-react";
import {
	getMeshSubtitleOffsets,
	type MeshOffsetSuggestion,
} from "@/lib/api/libraryTieIns";
import type { PlaybackSubtitleTrack } from "@/lib/api/playback";
import { formatOffset } from "@/lib/playback/subtitles/offset";

// The subtitle delay mesh members agree on for the shown track of this release, with a button
// that applies it. Shown only when it differs from the delay in use. The player may run
// without a query client, so the suggestions are read once per session here.
export default function MeshOffsetHint({
	playSessionId,
	track,
	offsetMs,
	onApply,
}: {
	playSessionId: string | null;
	track: PlaybackSubtitleTrack | null;
	offsetMs: number;
	onApply: (offsetMs: number) => void;
}) {
	const [loaded, setLoaded] = useState<{
		playSessionId: string;
		tracks: Record<string, MeshOffsetSuggestion>;
	} | null>(null);
	useEffect(() => {
		if (!playSessionId) return;
		let active = true;
		getMeshSubtitleOffsets(playSessionId).then(
			(tracks) => {
				if (active) setLoaded({ playSessionId, tracks });
			},
			() => {},
		);
		return () => {
			active = false;
		};
	}, [playSessionId]);
	const key = track?.trackKey;
	const suggestion =
		key && loaded?.playSessionId === playSessionId
			? loaded.tracks[key]
			: undefined;
	if (!suggestion || suggestion.offsetMs === offsetMs) return null;
	const members =
		suggestion.members === 1
			? "A mesh member uses"
			: `${suggestion.members} mesh members use`;
	return (
		<div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
			<Users className="w-3 h-3" />
			<span>
				{members} {formatOffset(suggestion.offsetMs)} for this release
			</span>
			<button
				type="button"
				onClick={() => onApply(suggestion.offsetMs)}
				className="px-2 py-1 rounded-lg bg-muted hover:bg-accent text-foreground transition cursor-pointer"
			>
				Use it
			</button>
		</div>
	);
}
