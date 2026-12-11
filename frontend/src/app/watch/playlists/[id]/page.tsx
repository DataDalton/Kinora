"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";
import WatchPlaylist from "@/components/watch/WatchPlaylist";

function PlaylistRoute() {
	const params = useParams();
	const id = Number(params.id);
	if (!Number.isInteger(id)) {
		return (
			<p
				className="text-lg text-muted-foreground text-center"
				style={{ padding: "120px 16px" }}
			>
				This address does not point to a playlist.
			</p>
		);
	}
	return <WatchPlaylist key={id} id={id} />;
}

export default function WatchPlaylistPage() {
	return (
		<Suspense fallback={null}>
			<PlaylistRoute />
		</Suspense>
	);
}
