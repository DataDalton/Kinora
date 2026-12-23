"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	BookMarked,
	Check,
	Compass,
	Film,
	Library,
	Loader2,
	Pencil,
	Play,
	Search,
	Trash2,
	Tv,
} from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import {
	BOOKMARKS_QUERY_KEY,
	deleteBookmark,
	getRecentBookmarks,
	updateBookmarkNote,
	type Bookmark,
} from "@/lib/api/playerExtras";
import { watchImageUrl } from "@/lib/api/watch";
import { formatTimecode } from "@/lib/playback/time";
import { MomentImage, useFrameLinks } from "./MomentImage";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageHeader,
	WatchPageMessage,
	WatchSectionHeading,
	WatchStatChip,
	watchIconButton,
	watchSecondaryButton,
	watchSmallButton,
	watchSmallPrimaryButton,
} from "./WatchPageParts";

// Bookmarks read per page.
const PAGE_SIZE = 50;

function itemTitle(entry: Bookmark): string {
	if (entry.showTitle)
		return [entry.showTitle, entry.episodeCode, entry.title]
			.filter(Boolean)
			.join(" · ");
	return entry.title ?? "Untitled";
}

export interface BookmarkGroup {
	key: string;
	title: string;
	episodic: boolean;
	entries: Bookmark[];
}

// Bookmarks grouped by movie or by show, in the order their newest bookmark was saved.
export function groupBookmarks(entries: Bookmark[]): BookmarkGroup[] {
	const groups = new Map<string, BookmarkGroup>();
	for (const entry of entries) {
		const episodic = Boolean(entry.showTitle);
		const title = entry.showTitle ?? entry.title ?? "Untitled";
		const key = episodic
			? `show:${entry.showTitle}`
			: `${entry.mediaType}:${entry.mediaId}`;
		const group = groups.get(key);
		if (group) group.entries.push(entry);
		else groups.set(key, { key, title, episodic, entries: [entry] });
	}
	return [...groups.values()];
}

function savedLabel(iso: string | null): string | null {
	if (!iso) return null;
	const date = new Date(iso);
	if (Number.isNaN(date.getTime())) return null;
	return `Saved ${date.toLocaleDateString(undefined, {
		month: "short",
		day: "numeric",
		year: "numeric",
	})}`;
}

function BookmarkCard({
	entry,
	frame,
}: {
	entry: Bookmark;
	frame: string | null | undefined;
}) {
	const queryClient = useQueryClient();
	const [editing, setEditing] = useState(false);
	const [note, setNote] = useState(entry.note ?? "");
	const refresh = () =>
		void queryClient.invalidateQueries({ queryKey: BOOKMARKS_QUERY_KEY });
	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: () => updateBookmarkNote(entry.id, note.trim() || null),
		onSuccess: () => {
			setEditing(false);
			refresh();
		},
	});
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => deleteBookmark(entry.id),
		onSuccess: refresh,
	});
	const image = watchImageUrl(entry.imagePath, "w780");
	const href = `/play/${entry.mediaType}/${entry.mediaId}?t=${Math.floor(entry.position)}`;
	const timecode = formatTimecode(entry.position);
	const episode = entry.showTitle
		? [entry.episodeCode, entry.title].filter(Boolean).join(" · ")
		: null;
	const saved = savedLabel(entry.createdAt);

	return (
		<li className="flex flex-col rounded-2xl overflow-hidden border border-border bg-card">
			<Link
				href={href}
				className="watch-focus relative block bg-muted"
				style={{ aspectRatio: "16 / 9" }}
				aria-label={`Play ${itemTitle(entry)} from ${timecode}`}
			>
				<MomentImage
					still={image}
					frame={frame}
					icon={entry.showTitle ? Tv : Film}
				/>
				<div
					className="absolute inset-0"
					style={{
						background:
							"linear-gradient(to top, rgba(10, 10, 10, 0.8) 0%, rgba(10, 10, 10, 0) 50%)",
					}}
				/>
				<span className="absolute inset-0 flex items-center justify-center">
					<span className="p-3 rounded-full bg-black/60 text-white">
						<Play className="w-6 h-6" />
					</span>
				</span>
				<span className="absolute left-2 bottom-2 inline-flex items-center gap-1.5 px-2 py-1 rounded-md bg-black/70 text-white text-sm font-mono font-semibold">
					<BookMarked className="w-3.5 h-3.5" />
					{timecode}
				</span>
			</Link>
			<div className="flex-1 flex flex-col gap-3 p-4">
				<div className="min-w-0">
					<p className="font-semibold truncate">
						{episode || itemTitle(entry)}
					</p>
					<p className="text-sm text-muted-foreground truncate">
						<span className="font-mono">{timecode}</span>
						{saved ? ` · ${saved}` : ""}
					</p>
				</div>
				{editing ? (
					<form
						className="flex flex-wrap items-center gap-2"
						onSubmit={(event) => {
							event.preventDefault();
							save.mutate();
						}}
					>
						<input
							type="text"
							value={note}
							maxLength={500}
							onChange={(event) => setNote(event.target.value)}
							aria-label="Bookmark note"
							autoFocus
							className="watch-focus flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
						/>
						<button
							type="submit"
							disabled={save.isPending}
							className={watchSmallButton}
						>
							<Check className="w-4 h-4" />
							Save
						</button>
					</form>
				) : (
					entry.note && (
						<p className="text-foreground/80 pl-3 border-l-2 border-primary/50">
							{entry.note}
						</p>
					)
				)}
				{(save.isError || remove.isError) && (
					<p className="text-sm text-destructive" role="alert">
						{apiErrorMessage(
							save.error ?? remove.error,
							"The bookmark could not be changed.",
						)}
					</p>
				)}
				{/* One row, so the remove button stays at its end. The note button gives up width first. */}
				<div
					className="flex items-center gap-2 min-w-0"
					style={{ marginTop: "auto" }}
				>
					<Link
						href={href}
						className={`${watchSmallPrimaryButton} flex-shrink-0`}
					>
						<Play className="w-4 h-4" />
						Play from here
					</Link>
					{!editing && (
						<button
							type="button"
							onClick={() => setEditing(true)}
							className={`${watchSmallButton} min-w-0`}
							title={entry.note ? "Edit note" : "Add a note"}
						>
							<Pencil className="w-4 h-4 flex-shrink-0" />
							<span className="truncate">
								{entry.note ? "Edit note" : "Add a note"}
							</span>
						</button>
					)}
					<button
						type="button"
						onClick={() => remove.mutate()}
						disabled={remove.isPending}
						className={`${watchIconButton} ml-auto flex-shrink-0`}
						aria-label={`Remove bookmark at ${timecode} in ${itemTitle(entry)}`}
						title="Remove"
					>
						{remove.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<Trash2 className="w-4 h-4" />
						)}
					</button>
				</div>
			</div>
		</li>
	);
}

// Every bookmark of the active profile, grouped by title, newest first.
export default function WatchBookmarks() {
	const [pages, setPages] = useState(1);
	const query = useQuery({
		queryKey: [...BOOKMARKS_QUERY_KEY, "recent", pages],
		queryFn: () => getRecentBookmarks(0, PAGE_SIZE * pages),
	});
	const entries = query.data?.bookmarks ?? [];
	const groups = groupBookmarks(entries);
	const frameLinks = useFrameLinks(
		entries.map((entry) => ({
			mediaType: entry.mediaType,
			mediaId: entry.mediaId,
			at: entry.position,
		})),
	);
	const frameOf = new Map(
		entries.map((entry, index) => [entry.id, frameLinks[index]]),
	);
	const more = Boolean(query.data?.more);

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<WatchPageHeader
				icon={BookMarked}
				title="Bookmarks"
				description="Moments saved from the player, ready to jump back to."
			>
				{entries.length > 0 && (
					<>
						<WatchStatChip icon={BookMarked}>
							{entries.length === 1
								? "1 bookmark"
								: `${entries.length}${more ? "+" : ""} bookmarks`}
						</WatchStatChip>
						<WatchStatChip icon={Library}>
							{groups.length === 1
								? "1 title"
								: `${groups.length} titles`}
						</WatchStatChip>
					</>
				)}
			</WatchPageHeader>
			{query.isPending ? (
				<WatchPageMessage>
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				</WatchPageMessage>
			) : query.isError ? (
				<WatchPageMessage>
					<p className="text-lg text-destructive" role="alert">
						{apiErrorMessage(
							query.error,
							"The bookmarks could not be read.",
						)}
					</p>
				</WatchPageMessage>
			) : entries.length === 0 ? (
				<WatchEmptyState
					icon={BookMarked}
					title="No bookmarks yet"
					text="Save a moment from the player with the bookmark button, with a note if you like, and it shows here to jump back to."
					actions={[
						{ href: "/watch", label: "Browse", icon: Compass },
						{
							href: "/watch/search",
							label: "Search",
							icon: Search,
						},
					]}
				/>
			) : (
				<div className="space-y-10">
					{groups.map((group) => (
						<section key={group.key} aria-label={group.title}>
							<WatchSectionHeading
								id={`bookmarks-${group.key}`}
								icon={group.episodic ? Tv : Film}
								title={group.title}
								count={group.entries.length}
							/>
							{/* Cards as wide as clip cards, so the whole action row fits on one line. */}
							<ul
								className="grid gap-5"
								style={{
									gridTemplateColumns:
										"repeat(auto-fill, minmax(min(100%, 380px), 1fr))",
								}}
							>
								{group.entries.map((entry) => (
									<BookmarkCard
										key={entry.id}
										entry={entry}
										frame={frameOf.get(entry.id)}
									/>
								))}
							</ul>
						</section>
					))}
					{more && (
						<div className="flex justify-center">
							<button
								type="button"
								onClick={() => setPages(pages + 1)}
								className={watchSecondaryButton}
							>
								Show more
							</button>
						</div>
					)}
				</div>
			)}
		</div>
	);
}
