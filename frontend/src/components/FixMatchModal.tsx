"use client";

import { useState } from "react";
import {
	keepPreviousData,
	useMutation,
	useQuery,
	useQueryClient,
} from "@tanstack/react-query";
import { AlertCircle, Check, Film, Loader2, Search, X } from "lucide-react";
import { useToast } from "@/components/toast/ToastProvider";
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	changeMatch,
	findMatches,
	LIBRARY_MATCH_QUERY_KEY,
	type MatchableType,
	type MatchCandidate,
} from "@/lib/api/libraryMatch";
import { watchImageUrl } from "@/lib/api/watch";
import { refreshWatchState } from "@/lib/api/watchState";
import { invalidateMediaItem } from "@/lib/mediaQueries";

interface FixMatchModalProps {
	mediaType: MatchableType;
	mediaId: number;
	mediaTitle: string;
	onClose: () => void;
}

const SEARCH_HINTS: Record<MatchableType, string> = {
	movie: "Movie name, or an IMDb or TMDB link",
	show: "Show name, or an IMDb or TMDB link",
	anime: "Anime name, or an AniList link",
};

function CandidateRow({
	candidate,
	selected,
	disabled,
	onSelect,
}: {
	candidate: MatchCandidate;
	selected: boolean;
	disabled: boolean;
	onSelect: () => void;
}) {
	const poster = watchImageUrl(candidate.posterPath, "w185");
	const title = candidate.title ?? candidate.originalTitle ?? "Untitled";
	const note = candidate.current
		? "Matched now"
		: candidate.libraryId !== null
			? "Already in your library"
			: null;
	return (
		<button
			type="button"
			role="radio"
			aria-checked={selected}
			disabled={disabled || note !== null}
			onClick={onSelect}
			className={`w-full flex items-start gap-3 p-3 text-left rounded-lg border-2 transition cursor-pointer disabled:cursor-not-allowed ${
				selected
					? "border-primary bg-primary/10"
					: "border-border hover:bg-accent"
			} ${note ? "opacity-60" : ""}`}
		>
			<span
				className="relative flex-shrink-0 rounded-lg overflow-hidden bg-muted flex items-center justify-center text-muted-foreground"
				style={{ width: 56, height: 84 }}
			>
				{poster ? (
					// eslint-disable-next-line @next/next/no-img-element -- remote artwork
					<img
						src={poster}
						alt=""
						loading="lazy"
						className="absolute inset-0 w-full h-full object-cover"
					/>
				) : (
					<Film className="w-6 h-6" />
				)}
			</span>
			<span className="flex-1 min-w-0">
				<span className="block font-medium">
					{title}
					{candidate.year !== null && (
						<span className="text-muted-foreground font-normal">
							{` (${candidate.year})`}
						</span>
					)}
				</span>
				{candidate.originalTitle &&
					candidate.originalTitle !== title && (
						<span className="block text-xs text-muted-foreground truncate">
							{candidate.originalTitle}
						</span>
					)}
				{note && (
					<span className="block text-xs font-medium text-primary">
						{note}
					</span>
				)}
				{candidate.overview && (
					<span className="mt-1 text-sm text-muted-foreground line-clamp-2">
						{candidate.overview}
					</span>
				)}
			</span>
			{selected && (
				<Check
					className="w-5 h-5 text-primary flex-shrink-0"
					aria-hidden
				/>
			)}
		</button>
	);
}

// Moves a library item that was matched to the wrong title onto the right one. Mounted only
// while open, so each opening starts from the name of the item's file.
export default function FixMatchModal({
	mediaType,
	mediaId,
	mediaTitle,
	onClose,
}: FixMatchModalProps) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [typed, setTyped] = useState(false);
	const [selectedId, setSelectedId] = useState<number | null>(null);
	const { searchText, searchTerm, changeSearchText } = useDebouncedSearch(
		() => setSelectedId(null),
	);

	const matches = useQuery({
		queryKey: [LIBRARY_MATCH_QUERY_KEY, mediaType, mediaId, searchTerm],
		queryFn: () => findMatches(mediaType, mediaId, searchTerm),
		placeholderData: keepPreviousData,
		staleTime: 60_000,
		retry: false,
	});

	const change = useMutation({
		meta: { inlineError: true },
		mutationFn: (externalId: number) =>
			changeMatch(mediaType, mediaId, externalId),
		onSuccess: (matched) => {
			invalidateMediaItem(queryClient, mediaType, mediaId);
			// The pages hold the id from the route as text, so it is compared as text.
			queryClient.invalidateQueries({
				predicate: ({ queryKey }) =>
					(queryKey[0] === `${mediaType}-credits` &&
						String(queryKey[1]) === String(mediaId)) ||
					(queryKey[0] === "files" &&
						queryKey[1] === mediaType &&
						String(queryKey[2]) === String(mediaId)),
			});
			// Results name the current match and the titles in the library, which both changed.
			queryClient.removeQueries({ queryKey: [LIBRARY_MATCH_QUERY_KEY] });
			refreshWatchState(queryClient);
			toast.success(`Matched to ${matched.title}`);
			onClose();
		},
	});

	const backdropProps = useModalDismiss({
		onClose,
		disabled: change.isPending,
	});

	const candidates = matches.data?.candidates ?? [];
	const selected = candidates.find(
		(candidate) => candidate.externalId === selectedId,
	);
	const searching = matches.isFetching;

	return (
		<div
			className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-labelledby="fix-match-title"
				className="bg-card text-card-foreground rounded-lg shadow-xl w-full max-w-2xl max-h-[90vh] flex flex-col border border-border"
			>
				<div className="flex items-center justify-between gap-3 p-4 border-b border-border">
					<div className="min-w-0">
						<h2
							id="fix-match-title"
							className="text-lg font-semibold"
						>
							Fix match
						</h2>
						<p className="text-sm text-muted-foreground truncate">
							{mediaTitle}
						</p>
					</div>
					<button
						type="button"
						onClick={onClose}
						disabled={change.isPending}
						aria-label="Close"
						className="p-2 hover:bg-muted rounded-lg transition cursor-pointer disabled:opacity-50"
					>
						<X className="w-5 h-5" />
					</button>
				</div>

				<div className="p-4 border-b border-border">
					<div className="relative">
						<Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-muted-foreground" />
						<input
							type="text"
							autoFocus
							value={
								typed ? searchText : (matches.data?.query ?? "")
							}
							onChange={(event) => {
								setTyped(true);
								changeSearchText(event.target.value);
							}}
							disabled={change.isPending}
							placeholder={SEARCH_HINTS[mediaType]}
							aria-label="Search for the right title"
							className="w-full pl-10 pr-10 py-2.5 bg-muted border border-border rounded-lg focus:outline-none focus:ring-2 focus:ring-primary text-sm"
						/>
						{searching && (
							<Loader2
								className="absolute right-3 top-1/2 -translate-y-1/2 w-5 h-5 animate-spin text-muted-foreground"
								aria-label="Searching"
							/>
						)}
					</div>
				</div>

				<div
					role="radiogroup"
					aria-label="Results"
					className="flex-1 overflow-y-auto p-4 space-y-2"
				>
					{matches.isError ? (
						<p
							role="alert"
							className="flex items-center gap-2 text-sm text-destructive"
						>
							<AlertCircle className="w-4 h-4 flex-shrink-0" />
							{apiErrorMessage(
								matches.error,
								"The search did not work. Try again.",
							)}
						</p>
					) : candidates.length > 0 ? (
						candidates.map((candidate) => (
							<CandidateRow
								key={candidate.externalId}
								candidate={candidate}
								selected={candidate.externalId === selectedId}
								disabled={change.isPending}
								onSelect={() =>
									setSelectedId(candidate.externalId)
								}
							/>
						))
					) : (
						!searching && (
							<p className="py-6 text-center text-sm text-muted-foreground">
								Nothing found. Try another name or paste a link.
							</p>
						)
					)}
				</div>

				<div className="p-4 border-t border-border space-y-3">
					{change.isError && (
						<p
							role="alert"
							className="flex items-center gap-2 text-sm text-destructive"
						>
							<AlertCircle className="w-4 h-4 flex-shrink-0" />
							{apiErrorMessage(
								change.error,
								"The match could not be changed. Try again.",
							)}
						</p>
					)}
					<p className="text-sm text-muted-foreground">
						Your files and watch history stay. Files keep their
						names until you rename them.
					</p>
					<div className="flex justify-end gap-2">
						<button
							type="button"
							onClick={onClose}
							disabled={change.isPending}
							className="px-4 py-2 border border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer disabled:opacity-50"
						>
							Cancel
						</button>
						<button
							type="button"
							onClick={() =>
								selected && change.mutate(selected.externalId)
							}
							disabled={!selected || change.isPending}
							className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
						>
							{change.isPending && (
								<Loader2 className="w-4 h-4 animate-spin" />
							)}
							{change.isPending
								? "Changing..."
								: "Use this title"}
						</button>
					</div>
				</div>
			</div>
		</div>
	);
}
