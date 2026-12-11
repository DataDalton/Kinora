"use client";

import Link from "next/link";
import { Play } from "lucide-react";
import { playHref } from "@/components/player/PlayButtons";
import {
	watchImageUrl,
	type ExtraKind,
	type WatchDetail,
	type WatchExtra,
} from "@/lib/api/watch";
import { formatDuration } from "@/lib/format";
import { FrameLayer } from "./MomentImage";
import ScrollRow from "./ScrollRow";
import { WIDE_CARD_WIDTH } from "./WatchCard";

// Headings of each kind, in the order the groups show.
export const EXTRA_KIND_HEADINGS: Array<[ExtraKind, string]> = [
	["trailer", "Trailers"],
	["featurette", "Featurettes"],
	["behindTheScenes", "Behind the scenes"],
	["deletedScene", "Deleted scenes"],
	["interview", "Interviews"],
	["scene", "Scenes"],
	["short", "Shorts"],
	["other", "Other extras"],
];

export interface ExtraGroup {
	key: string;
	heading: string;
	extras: WatchExtra[];
}

function seasonName(seasonNumber: number): string {
	return seasonNumber === 0 ? "Specials" : `Season ${seasonNumber}`;
}

// Extras of one kind, those directly in the extras folder first, then one group per subfolder
// under the subfolder's name.
function kindGroups(
	extras: WatchExtra[],
	keyPrefix: string,
	heading: (kindHeading: string, group: string | null) => string,
): ExtraGroup[] {
	const groups: ExtraGroup[] = [];
	for (const [kind, kindHeading] of EXTRA_KIND_HEADINGS) {
		const ofKind = extras.filter((extra) => extra.kind === kind);
		const loose = ofKind.filter((extra) => !extra.group);
		if (loose.length > 0)
			groups.push({
				key: `${keyPrefix}${kind}`,
				heading: heading(kindHeading, null),
				extras: loose,
			});
		const names = [
			...new Set(
				ofKind
					.map((extra) => extra.group)
					.filter((group): group is string => !!group),
			),
		];
		for (const name of names)
			groups.push({
				key: `${keyPrefix}${kind}-${name}`,
				heading: heading(kindHeading, name),
				extras: ofKind.filter((extra) => extra.group === name),
			});
	}
	return groups;
}

// The title's own extras grouped by kind and subfolder, then each season's extras in one group
// per season, with a season's subfolders as groups of their own. Groups keep the server's order.
export function groupExtras(extras: WatchExtra[]): ExtraGroup[] {
	const groups = kindGroups(
		extras.filter((extra) => extra.seasonNumber === null),
		"",
		(kindHeading, group) => group ?? kindHeading,
	);
	const seasons = [
		...new Set(
			extras
				.map((extra) => extra.seasonNumber)
				.filter((season): season is number => season !== null),
		),
	].sort((a, b) => a - b);
	for (const season of seasons) {
		const ofSeason = extras.filter(
			(extra) => extra.seasonNumber === season,
		);
		const loose = ofSeason.filter((extra) => !extra.group);
		if (loose.length > 0)
			groups.push({
				key: `season-${season}`,
				heading: seasonName(season),
				extras: loose,
			});
		groups.push(
			...kindGroups(
				ofSeason.filter((extra) => !!extra.group),
				`season-${season}-`,
				(_kindHeading, group) => `${group} (${seasonName(season)})`,
			),
		);
	}
	return groups;
}

function ExtraCard({
	extra,
	backdrop,
}: {
	extra: WatchExtra;
	backdrop: string | null;
}) {
	const duration =
		extra.durationSeconds && extra.durationSeconds > 0
			? formatDuration(extra.durationSeconds)
			: null;
	return (
		<Link
			href={playHref("extra", extra.id)}
			className="watch-card block flex-shrink-0 rounded-xl p-1 cursor-pointer"
			style={{ width: WIDE_CARD_WIDTH }}
			aria-label={`Play ${extra.title}`}
		>
			<div
				className="relative w-full overflow-hidden rounded-xl bg-muted"
				style={{ aspectRatio: "16 / 9" }}
			>
				{/* A title without artwork leaves the plain card under the play button. */}
				{backdrop && (
					// eslint-disable-next-line @next/next/no-img-element -- remote artwork at a size picked per card
					<img
						src={backdrop}
						alt=""
						loading="lazy"
						decoding="async"
						className="absolute inset-0 w-full h-full object-cover"
					/>
				)}
				{/* A frame of the extra's file covers the title's backdrop once the file was probed. */}
				{extra.thumbnailUrl && (
					<FrameLayer
						key={extra.thumbnailUrl}
						src={extra.thumbnailUrl}
					/>
				)}
				<span className="absolute inset-0 flex items-center justify-center">
					<span className="p-3 rounded-full bg-black/60 text-white">
						<Play className="w-6 h-6" />
					</span>
				</span>
			</div>
			<div className="mt-2 min-w-0 text-left">
				<p className="font-medium truncate text-foreground">
					{extra.title}
				</p>
				<p className="text-sm text-muted-foreground truncate">
					{duration ?? " "}
				</p>
			</div>
		</Link>
	);
}

// The Extras section of a movie, show or anime page, hidden when the title has none.
export default function DetailExtras({ detail }: { detail: WatchDetail }) {
	const extras = detail.extras ?? [];
	if (extras.length === 0) return null;
	const backdrop = watchImageUrl(
		detail.backdropPath ?? detail.posterPath,
		"w780",
	);
	return (
		<section aria-label="Extras" className="space-y-6">
			<h2 className="text-2xl font-semibold">Extras</h2>
			{groupExtras(extras).map((group) => (
				<div key={group.key} className="space-y-3">
					<h3 className="text-lg font-semibold">{group.heading}</h3>
					<ScrollRow
						label={group.heading}
						itemCount={group.extras.length}
						className="flex gap-3 overflow-x-auto py-2"
					>
						{group.extras.map((extra) => (
							<ExtraCard
								key={extra.id}
								extra={extra}
								backdrop={backdrop}
							/>
						))}
					</ScrollRow>
				</div>
			))}
		</section>
	);
}
