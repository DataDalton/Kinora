"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, BookmarkPlus, Loader2, Play, Trash2 } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	addBookmark,
	BOOKMARKS_QUERY_KEY,
	deleteBookmark,
	getItemBookmarks,
	type VideoMediaType,
} from "@/lib/api/playerExtras";
import { formatTimecode } from "@/lib/playback/time";

interface BookmarksPanelProps {
	mediaType: VideoMediaType;
	mediaId: number;
	// The playback position when the panel opened, which a new bookmark saves.
	position: number;
	onJump: (seconds: number) => void;
	onClose: () => void;
	open?: boolean;
}

const INPUT_CLASS =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";

// Saves the current moment with a note and lists the profile's bookmarks of this item.
export default function BookmarksPanel({
	mediaType,
	mediaId,
	position,
	onJump,
	onClose,
	open = true,
}: BookmarksPanelProps) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const queryClient = useQueryClient();
	const queryKey = [...BOOKMARKS_QUERY_KEY, mediaType, mediaId];
	const listed = useQuery({
		queryKey,
		queryFn: () => getItemBookmarks(mediaType, mediaId),
	});
	const [note, setNote] = useState("");
	const refresh = () => {
		void queryClient.invalidateQueries({ queryKey: BOOKMARKS_QUERY_KEY });
	};
	const add = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			addBookmark(mediaType, mediaId, position, note.trim() || null),
		onSuccess: () => {
			setNote("");
			refresh();
		},
	});
	const remove = useMutation({
		mutationFn: (id: number) => deleteBookmark(id),
		onSuccess: refresh,
	});
	const bookmarks = listed.data ?? [];

	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				role="dialog"
				aria-label="Bookmarks"
				className="absolute right-4 w-80 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-4 space-y-4"
				style={{
					bottom: "var(--player-menu-bottom, 96px)",
					maxHeight:
						"calc(100% - var(--player-menu-bottom, 96px) - 16px)",
					overflowY: "auto",
				}}
			>
				<p className="flex items-center gap-2 text-xs font-medium text-muted-foreground uppercase tracking-wider">
					<Bookmark className="w-3 h-3" />
					Bookmarks
				</p>
				<form
					className="space-y-2"
					onSubmit={(event) => {
						event.preventDefault();
						add.mutate();
					}}
				>
					<input
						type="text"
						value={note}
						maxLength={500}
						onChange={(event) => setNote(event.target.value)}
						placeholder="Note, optional"
						aria-label="Bookmark note"
						className={INPUT_CLASS}
					/>
					<button
						type="submit"
						disabled={add.isPending}
						className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
					>
						{add.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<BookmarkPlus className="w-4 h-4" />
						)}
						Save {formatTimecode(position)}
					</button>
					{add.isError && (
						<p className="text-sm text-destructive" role="alert">
							{apiErrorMessage(
								add.error,
								"The bookmark could not be saved.",
							)}
						</p>
					)}
				</form>
				{listed.isPending ? (
					<Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />
				) : bookmarks.length === 0 ? (
					<p className="text-sm text-muted-foreground">
						No bookmarks in this title yet.
					</p>
				) : (
					<ul className="space-y-1">
						{bookmarks.map((entry) => (
							<li
								key={entry.id}
								className="flex items-center gap-2"
							>
								<button
									type="button"
									onClick={() => {
										onJump(entry.position);
										onClose();
									}}
									className="flex-1 min-w-0 flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-accent text-left text-sm cursor-pointer"
									aria-label={`Jump to ${formatTimecode(entry.position)}`}
								>
									<Play className="w-4 h-4 shrink-0" />
									<span className="font-mono">
										{formatTimecode(entry.position)}
									</span>
									<span className="truncate text-muted-foreground">
										{entry.note ?? ""}
									</span>
								</button>
								<button
									type="button"
									onClick={() => remove.mutate(entry.id)}
									className="p-2 rounded-lg text-muted-foreground hover:text-destructive hover:bg-accent transition cursor-pointer"
									aria-label={`Remove bookmark at ${formatTimecode(entry.position)}`}
								>
									<Trash2 className="w-4 h-4" />
								</button>
							</li>
						))}
					</ul>
				)}
			</div>
		</div>
	);
}
