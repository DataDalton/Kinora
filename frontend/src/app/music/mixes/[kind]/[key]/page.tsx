"use client";

import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import TrackListPage from "@/components/music/TrackListPage";
import {
	getAutoPlaylist,
	getMoodMix,
	MUSIC_LIBRARY_KEY,
} from "@/lib/api/musicLibrary";

function decoded(value: string): string {
	try {
		return decodeURIComponent(value);
	} catch {
		return value;
	}
}

// An automatic playlist, such as On Repeat or a decade mix, or a mood mix.
export default function MixPage() {
	const params = useParams<{ kind: string; key: string }>();
	const kind = params?.kind === "mood" ? "mood" : "auto";
	const key = decoded(params?.key ?? "");
	const { data, isLoading, error } = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "mix", kind, key],
		queryFn: () =>
			kind === "mood" ? getMoodMix(key) : getAutoPlaylist(key),
		enabled: key.length > 0,
	});
	return (
		<TrackListPage
			title={data?.name ?? (kind === "mood" ? "Mood mix" : "Mix")}
			description={
				kind === "mood"
					? "Songs picked by tempo, energy and mood"
					: "Made from what this profile plays, kept up to date"
			}
			tracks={data?.tracks ?? []}
			loading={isLoading}
			error={error}
			emptyText="No songs in this mix yet."
		/>
	);
}
