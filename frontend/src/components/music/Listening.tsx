"use client";

import { useState, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Heart, Star } from "lucide-react";
import {
	getListening,
	MUSIC_LIBRARY_KEY,
	setRating,
	type ListeningMap,
} from "@/lib/api/musicLibrary";
import { withCleanup } from "@/lib/withCleanup";

// Likes, 1 to 5 star ratings and play counts of the active profile for tracks and albums.

const MAX_RATING = 5;

// The like, rating and play count of the named tracks and albums. Lists without these
// fields, such as the library's own track tables, read them here in one request.
export function useListening(
	trackIds: number[],
	albumIds: number[] = [],
	enabled = true,
): ListeningMap {
	const tracks = [...trackIds].sort((first, second) => first - second);
	const albums = [...albumIds].sort((first, second) => first - second);
	const { data } = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "listening", tracks, albums],
		queryFn: () => getListening(tracks, albums),
		enabled: enabled && tracks.length + albums.length > 0,
		staleTime: 30 * 1000,
	});
	return data ?? { tracks: {}, albums: {} };
}

// Re-reads every list that shows likes or ratings after one changed.
function useRefreshListening() {
	const queryClient = useQueryClient();
	return () =>
		queryClient.invalidateQueries({ queryKey: [MUSIC_LIBRARY_KEY] });
}

interface ItemProps {
	mediaType: "track" | "album";
	id: number;
	title: string;
}

export function LikeButton({
	mediaType,
	id,
	title,
	liked,
	className = "p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50",
	iconClassName = "w-4 h-4",
}: ItemProps & {
	liked: boolean;
	className?: string;
	iconClassName?: string;
}) {
	// The choice shows at once and stays until the next list read confirms it.
	const [chosen, setChosen] = useState<boolean | null>(null);
	const [saving, setSaving] = useState(false);
	const refresh = useRefreshListening();
	const shown = chosen ?? liked;

	const toggle = async () => {
		const next = !shown;
		setChosen(next);
		setSaving(true);
		await withCleanup(
			async () => {
				try {
					const answer = await setRating(mediaType, id, {
						liked: next,
					});
					setChosen(answer?.liked ?? next);
					refresh();
				} catch {
					setChosen(null);
				}
			},
			() => {
				setSaving(false);
			},
		);
	};

	return (
		<button
			type="button"
			onClick={toggle}
			disabled={saving}
			aria-pressed={shown}
			aria-label={shown ? `Unlike ${title}` : `Like ${title}`}
			title={shown ? "Liked" : "Like"}
			className={className}
		>
			<Heart
				className={`${iconClassName} ${shown ? "text-red-500" : ""}`}
				fill={shown ? "currentColor" : "none"}
			/>
		</button>
	);
}

export function RatingStars({
	mediaType,
	id,
	title,
	rating,
	size = "w-4 h-4",
}: ItemProps & { rating: number | null; size?: string }) {
	const [chosen, setChosen] = useState<number | null | undefined>(undefined);
	const refresh = useRefreshListening();
	const shown = chosen === undefined ? rating : chosen;

	const choose = async (value: number) => {
		// Choosing the current rating again clears it.
		const clear = value === shown;
		setChosen(clear ? null : value);
		try {
			const answer = await setRating(
				mediaType,
				id,
				clear ? { clearRating: true } : { rating: value },
			);
			setChosen(answer ? answer.rating : clear ? null : value);
			refresh();
		} catch {
			setChosen(undefined);
		}
	};

	const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
		const current = shown ?? 0;
		if (event.key === "ArrowRight" || event.key === "ArrowUp") {
			event.preventDefault();
			if (current < MAX_RATING) void choose(current + 1);
		} else if (event.key === "ArrowLeft" || event.key === "ArrowDown") {
			event.preventDefault();
			if (current > 1) void choose(current - 1);
		}
	};

	return (
		<div
			role="radiogroup"
			aria-label={`Rating of ${title}`}
			className="inline-flex items-center"
			onKeyDown={onKeyDown}
		>
			{Array.from({ length: MAX_RATING }, (_, index) => index + 1).map(
				(value) => {
					const filled = shown !== null && value <= shown;
					return (
						<button
							key={value}
							type="button"
							role="radio"
							aria-checked={shown === value}
							aria-label={
								value === 1 ? "1 star" : `${value} stars`
							}
							tabIndex={(shown ?? 1) === value ? 0 : -1}
							onClick={() => void choose(value)}
							className="p-0.5 rounded hover:bg-muted transition cursor-pointer"
						>
							<Star
								className={`${size} ${filled ? "text-yellow-400" : "text-muted-foreground"}`}
								fill={filled ? "currentColor" : "none"}
							/>
						</button>
					);
				},
			)}
		</div>
	);
}

export function playCountLabel(count: number): string {
	return count === 1 ? "1 play" : `${count} plays`;
}
