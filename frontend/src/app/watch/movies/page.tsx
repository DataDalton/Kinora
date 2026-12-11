"use client";

import { Film } from "lucide-react";
import WatchBrowse from "@/components/watch/WatchBrowse";

export default function WatchMoviesPage() {
	return (
		<WatchBrowse
			section="movies"
			title="Movies"
			icon={Film}
			noun={{ singular: "movie", plural: "movies" }}
			shuffleTypes="movie"
		/>
	);
}
