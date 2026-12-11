"use client";

import type { ReactNode } from "react";
import { Loader2, Shuffle } from "lucide-react";
import PageHeader from "@/components/PageHeader";
import { usePermissions } from "@/contexts/PermissionContext";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import { apiErrorMessage } from "@/lib/apiError";
import { pageWidthClass } from "@/lib/pageLayout";
import { playableQueue, type TrackCard } from "@/lib/api/musicLibrary";
import { MusicNav, PlayAllButton } from "./MusicNav";
import TrackList from "./TrackList";

function shuffled<T>(items: T[]): T[] {
	const copy = [...items];
	for (let index = copy.length - 1; index > 0; index--) {
		const swap = Math.floor(Math.random() * (index + 1));
		[copy[index], copy[swap]] = [copy[swap], copy[index]];
	}
	return copy;
}

// A music page that is one list of tracks with play and shuffle, such as a mix, the liked
// songs or the recently played ones.
export default function TrackListPage({
	title,
	description,
	tracks,
	loading,
	error,
	emptyText,
	children,
}: {
	title: string;
	description: string;
	tracks: TrackCard[];
	loading: boolean;
	error?: unknown;
	emptyText: string;
	// Shown between the buttons and the list.
	children?: ReactNode;
}) {
	const player = useMusicPlayer();
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("music.play");
	const queue = playableQueue(tracks);
	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title={title}
				description={description}
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8 space-y-6`}>
				<MusicNav />
				{canPlay && (
					<div className="flex flex-wrap gap-2">
						<PlayAllButton tracks={tracks} />
						<button
							type="button"
							disabled={queue.length === 0}
							onClick={() => player.playQueue(shuffled(queue), 0)}
							className="flex items-center gap-2 px-4 py-2 bg-card border-2 border-border text-foreground rounded-lg hover:bg-accent transition font-medium whitespace-nowrap cursor-pointer disabled:opacity-50"
						>
							<Shuffle className="w-4 h-4" />
							Shuffle
						</button>
					</div>
				)}
				{children}
				{loading ? (
					<div className="flex justify-center py-12">
						<Loader2 className="w-8 h-8 animate-spin text-primary" />
					</div>
				) : error ? (
					<p role="alert" className="text-destructive">
						{apiErrorMessage(error, "This list could not load.")}
					</p>
				) : (
					<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden">
						<TrackList
							tracks={tracks}
							label={title}
							canPlay={canPlay}
							emptyText={emptyText}
						/>
					</div>
				)}
			</div>
		</div>
	);
}
