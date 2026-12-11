"use client";

import { useQuery } from "@tanstack/react-query";
import {
	BROWSE_QUERY_KEY,
	getBrowseSummary,
	type BrowseSection,
	type BrowseStats,
} from "@/lib/api/watchBrowse";
import { watchImageUrl } from "@/lib/api/watch";

// The banner at the top of a browse page. Backdrops of the library drift slowly behind the
// page title and a line of counts. Music uses album covers.

// Tiles in one copy of a collage row, so a copy is wider than the widest screen.
const TILES_PER_COPY = 10;

function plural(count: number, singular: string, many: string): string {
	return `${count.toLocaleString()} ${count === 1 ? singular : many}`;
}

// The counts line of a section, the library total first and then the titles in progress.
// Music lists albums, artists and songs. Counts of zero after the first are left out.
export function bannerStatsLine(
	section: BrowseSection,
	stats: BrowseStats,
): string[] {
	const parts: string[] = [];
	const add = (
		value: number | undefined,
		text: (count: number) => string,
	) => {
		if (value !== undefined && value > 0) parts.push(text(value));
	};
	if (section === "albums") {
		parts.push(plural(stats.albums ?? 0, "album", "albums"));
		add(stats.artists, (count) => plural(count, "artist", "artists"));
		add(stats.tracks, (count) => plural(count, "song", "songs"));
		return parts;
	}
	parts.push(
		section === "movies"
			? plural(stats.total ?? 0, "movie", "movies")
			: plural(stats.total ?? 0, "show", "shows"),
	);
	add(stats.inProgress, (count) => `${count.toLocaleString()} in progress`);
	return parts;
}

// Repeats the images until a copy holds TILES_PER_COPY tiles.
function fillCopy(images: string[]): string[] {
	if (images.length === 0) return [];
	const copy: string[] = [];
	while (copy.length < TILES_PER_COPY) copy.push(...images);
	return copy;
}

function CollageRow({
	images,
	square,
	reverse,
}: {
	images: string[];
	square: boolean;
	reverse: boolean;
}) {
	const copy = fillCopy(images);
	return (
		<div className="watch-banner-row">
			<div
				className={`watch-banner-track${reverse ? " watch-banner-track-reverse" : ""}`}
			>
				{[...copy, ...copy].map((image, index) => (
					// eslint-disable-next-line @next/next/no-img-element -- remote backdrop tiles of the banner
					<img
						key={index}
						src={image}
						alt=""
						loading="lazy"
						decoding="async"
						className="watch-banner-tile"
						style={{ aspectRatio: square ? "1 / 1" : "16 / 9" }}
					/>
				))}
			</div>
		</div>
	);
}

export default function WatchBrowseBanner({
	section,
	title,
}: {
	section: BrowseSection;
	title: string;
}) {
	const summary = useQuery({
		queryKey: [BROWSE_QUERY_KEY, "summary", section],
		queryFn: () => getBrowseSummary(section),
		staleTime: 60_000,
	});
	const square = section === "albums";
	const images = (summary.data?.images ?? [])
		.map((image) => watchImageUrl(image, "w780"))
		.filter((image): image is string => image !== null);
	const rows =
		images.length > 1
			? [
					images.filter((_, index) => index % 2 === 0),
					images.filter((_, index) => index % 2 === 1),
				]
			: [images, images];
	const statsLine = summary.data
		? bannerStatsLine(section, summary.data.stats)
		: [];

	return (
		<section
			className="watch-banner relative w-full overflow-hidden"
			aria-label={title}
			style={images.length > 0 ? undefined : { minHeight: 0 }}
		>
			{images.length > 0 && (
				<div className="watch-banner-collage" aria-hidden>
					{rows.map((row, index) => (
						<CollageRow
							key={index}
							images={row}
							square={square}
							reverse={index === 1}
						/>
					))}
				</div>
			)}
			<div className="watch-banner-shade absolute inset-0" />
			<div className="watch-banner-content relative flex flex-wrap items-end gap-6">
				<div className="min-w-0">
					<h1
						className="font-bold text-white"
						style={{
							fontSize: "clamp(2rem, 4vw, 3.5rem)",
							lineHeight: 1.05,
						}}
					>
						{title}
					</h1>
					{statsLine.length > 0 && (
						<p
							className="text-white/85 mt-2"
							style={{
								fontSize: "clamp(1rem, 1.2vw, 1.25rem)",
							}}
						>
							{statsLine.map((part, index) => (
								<span key={part}>
									{index > 0 && " "}
									<span style={{ whiteSpace: "nowrap" }}>
										{index < statsLine.length - 1
											? `${part} ·`
											: part}
									</span>
								</span>
							))}
						</p>
					)}
				</div>
			</div>
		</section>
	);
}
