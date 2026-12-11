"use client";

import { Tv } from "lucide-react";
import WatchBrowse from "@/components/watch/WatchBrowse";

// Shows and anime together. The genre filter narrows them, anime included.
export default function WatchShowsPage() {
	return (
		<WatchBrowse
			section="shows"
			title="Shows"
			icon={Tv}
			noun={{ singular: "show", plural: "shows" }}
			shuffleTypes="show,anime"
		/>
	);
}
