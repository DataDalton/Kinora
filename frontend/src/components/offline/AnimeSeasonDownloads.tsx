"use client";

import { usePermissions } from "@/contexts/PermissionContext";
import { DOWNLOAD_PERMISSION } from "@/lib/api/offline";
import DeviceDownloadButton from "./DeviceDownloadButton";

interface SeasonEpisode {
	season_number: number | null;
	has_file: boolean;
}

// The seasons of an anime that have at least one episode with a file, in order. An episode
// without a season number counts as season 1, the way the server groups a season download.
export function animeDownloadSeasons(episodes: SeasonEpisode[]): number[] {
	const seasons = new Set<number>();
	for (const episode of episodes) {
		if (episode.has_file) seasons.add(episode.season_number ?? 1);
	}
	return [...seasons].sort((a, b) => a - b);
}

export function seasonLabel(seasonNumber: number): string {
	return seasonNumber === 0 ? "Specials" : `Season ${seasonNumber}`;
}

// One device download button per season of an anime, like the season rows of a show. Hidden
// for accounts that can't download to devices or play anime.
export default function AnimeSeasonDownloads({
	animeId,
	animeTitle,
	episodes,
}: {
	animeId: number;
	animeTitle: string;
	episodes: SeasonEpisode[];
}) {
	const { hasPermission, loading } = usePermissions();
	const seasons = animeDownloadSeasons(episodes);
	if (
		loading ||
		!hasPermission(DOWNLOAD_PERMISSION) ||
		!hasPermission("anime.play") ||
		seasons.length === 0
	)
		return null;
	return (
		<div className="flex flex-wrap items-center gap-2 px-6 py-3 border-t border-border">
			{seasons.map((seasonNumber) => (
				<span
					key={seasonNumber}
					className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm"
				>
					{seasonLabel(seasonNumber)}
					<DeviceDownloadButton
						variant="icon"
						target={{
							kind: "season",
							showType: "anime",
							showId: animeId,
							seasonNumber,
						}}
						title={`${animeTitle} ${seasonLabel(seasonNumber)}`}
					/>
				</span>
			))}
		</div>
	);
}
