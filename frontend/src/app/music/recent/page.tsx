"use client";

import { useQuery } from "@tanstack/react-query";
import TrackListPage from "@/components/music/TrackListPage";
import { getRecentlyPlayed, MUSIC_LIBRARY_KEY } from "@/lib/api/musicLibrary";

const RECENT_LIMIT = 100;

// The songs this profile played last, newest first.
export default function RecentlyPlayedPage() {
	const { data, isLoading, error } = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "recently-played", RECENT_LIMIT],
		queryFn: () => getRecentlyPlayed(RECENT_LIMIT),
	});
	return (
		<TrackListPage
			title="Recently played"
			description="The songs this profile played last"
			tracks={data ?? []}
			loading={isLoading}
			error={error}
			emptyText="Nothing played yet."
		/>
	);
}
