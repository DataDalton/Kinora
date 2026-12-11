"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { LucideIcon } from "lucide-react";
import {
	FRAME_BATCH_SIZE,
	getFrameLinks,
	type FrameMoment,
} from "@/lib/api/playerExtras";
import { SPOILER_IMAGE_STYLE } from "./spoilers";

// Frame links stay valid for a day or more, so a page reads them again only after this long.
const FRAME_LINK_STALE_MS = 60 * 60 * 1000;
// Media types with a video file to take a frame from.
const VIDEO_TYPES = new Set<string>(["movie", "episode", "anime_episode"]);

// Frame links of each moment in order, undefined while they load and null where there is no picture.
export function useFrameLinks(
	moments: FrameMoment[],
): (string | null | undefined)[] {
	const query = useQuery({
		queryKey: [
			"playback",
			"frames",
			moments.map(
				(moment) =>
					`${moment.mediaType}:${moment.mediaId}:${Math.floor(moment.at)}`,
			),
		],
		queryFn: async () => {
			const video = moments.filter((moment) =>
				VIDEO_TYPES.has(moment.mediaType),
			);
			const batches: FrameMoment[][] = [];
			for (let start = 0; start < video.length; start += FRAME_BATCH_SIZE)
				batches.push(video.slice(start, start + FRAME_BATCH_SIZE));
			const answers = (
				await Promise.all(batches.map(getFrameLinks))
			).flat();
			let next = 0;
			return moments.map((moment) =>
				VIDEO_TYPES.has(moment.mediaType)
					? (answers[next++] ?? null)
					: null,
			);
		},
		enabled: moments.length > 0,
		staleTime: FRAME_LINK_STALE_MS,
		gcTime: FRAME_LINK_STALE_MS,
		retry: false,
	});
	return moments.map((_moment, index) =>
		query.isError
			? null
			: query.data
				? (query.data[index] ?? null)
				: undefined,
	);
}

// The frame picture fades in over what is below it once it loads, and is dropped when it
// fails. spoiler blurs it the way stills of unwatched episodes are blurred.
// Dims the image of a watched episode so its row reads as done at a glance.
export const WATCHED_IMAGE_STYLE = { filter: "brightness(0.55) saturate(0.7)" };

export function FrameLayer({
	src,
	spoiler = false,
	watched = false,
}: {
	src: string;
	spoiler?: boolean;
	watched?: boolean;
}) {
	const [loaded, setLoaded] = useState(false);
	const [failed, setFailed] = useState(false);
	if (failed) return null;
	return (
		// eslint-disable-next-line @next/next/no-img-element -- frame served by the stream service
		<img
			src={src}
			alt=""
			loading="lazy"
			onLoad={() => setLoaded(true)}
			onError={() => setFailed(true)}
			data-frame-image
			data-spoiler-hidden={spoiler ? "" : undefined}
			className="absolute inset-0 w-full h-full object-cover"
			style={{
				...(spoiler
					? SPOILER_IMAGE_STYLE
					: watched
						? WATCHED_IMAGE_STYLE
						: undefined),
				opacity: loaded ? 1 : 0,
				transition: "opacity 300ms ease",
			}}
		/>
	);
}

// The picture of a moment. The item's still shows while the frame loads and when there is none.
export function MomentImage({
	still,
	frame,
	icon: Icon,
}: {
	still: string | null;
	frame: string | null | undefined;
	icon: LucideIcon;
}) {
	return (
		<>
			{still ? (
				// eslint-disable-next-line @next/next/no-img-element -- remote artwork
				<img
					src={still}
					alt=""
					loading="lazy"
					className="absolute inset-0 w-full h-full object-cover"
				/>
			) : (
				<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
					<Icon className="w-10 h-10" />
				</div>
			)}
			{frame && <FrameLayer key={frame} src={frame} />}
		</>
	);
}
