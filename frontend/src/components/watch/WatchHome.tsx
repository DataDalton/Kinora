"use client";

import { useQuery } from "@tanstack/react-query";
import { Loader2, Tv } from "lucide-react";
import { getWatchHome, WATCH_QUERY_KEY } from "@/lib/api/watch";
import WatchHero, { PlaySomethingButton } from "./WatchHero";
import WatchRow from "./WatchRow";
import { ArrivingSoonRow } from "./ArrivingSoon";

export default function WatchHome() {
	const { data, isPending, isError, refetch } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "home"],
		queryFn: getWatchHome,
		staleTime: 30_000,
	});

	if (isPending) {
		return (
			<div
				className="flex items-center justify-center"
				style={{ minHeight: "100vh" }}
			>
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	}

	if (isError) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<p className="text-lg text-muted-foreground">
					The home screen could not be loaded.
				</p>
				<button
					type="button"
					onClick={() => refetch()}
					data-spatial-default
					className="watch-focus px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer"
				>
					Try again
				</button>
			</div>
		);
	}

	const rows = data.rows;
	if (rows.length === 0) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<Tv className="w-14 h-14 text-muted-foreground" />
				<p className="text-lg text-muted-foreground">
					There is nothing to watch yet. Items show here once their
					files are in the library.
				</p>
				<PlaySomethingButton />
			</div>
		);
	}

	return (
		<div className="pb-12">
			<WatchHero rows={rows} />
			<div
				className="flex flex-col gap-6 relative"
				style={{ marginTop: -24 }}
			>
				<ArrivingSoonRow />
				{rows.map((row) => (
					<WatchRow key={row.id} row={row} />
				))}
			</div>
		</div>
	);
}
