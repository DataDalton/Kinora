"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Disc3,
	ListMusic,
	ListPlus,
	Loader2,
	MoreHorizontal,
	Plus,
	Radio,
	User,
	X,
} from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import {
	addToPlaylist,
	createPlaylist,
	getRadio,
	listPlaylists,
	MUSIC_LIBRARY_KEY,
	playableQueue,
	type PlaylistSource,
	type PlaylistSummary,
} from "@/lib/api/musicLibrary";
import { withCleanup } from "@/lib/withCleanup";

// What a music menu acts on.
export type MusicItem =
	| {
			kind: "track";
			id: number;
			title: string;
			albumId?: number | null;
			artistId?: number | null;
	  }
	| { kind: "album"; id: number; title: string; artistId?: number | null }
	| { kind: "artist"; id: number; title: string }
	| { kind: "playlist"; id: number; title: string };

export function playlistSourceOf(item: MusicItem): PlaylistSource {
	switch (item.kind) {
		case "track":
			return { trackIds: [item.id] };
		case "album":
			return { albumId: item.id };
		case "artist":
			return { artistId: item.id };
		case "playlist":
			return { playlistId: item.id };
	}
}

export const PLAYLISTS_QUERY_KEY = [MUSIC_LIBRARY_KEY, "playlists"];

export function usePlaylists(enabled = true) {
	return useQuery({
		queryKey: PLAYLISTS_QUERY_KEY,
		queryFn: listPlaylists,
		enabled,
		staleTime: 30 * 1000,
	});
}

// Starts a radio from a track or an artist and plays it. Returns the start function and
// the last failure.
export function useStartRadio() {
	const player = useMusicPlayer();
	const [error, setError] = useState<string | null>(null);
	const [starting, setStarting] = useState(false);
	const start = async (
		seed: { trackId: number } | { artistId: number },
	): Promise<boolean> => {
		setStarting(true);
		setError(null);
		return withCleanup(
			async () => {
				try {
					const radio = await getRadio(seed);
					const queue = playableQueue(radio?.tracks ?? []);
					if (queue.length === 0) {
						setError(
							"No songs in the library to play on this radio yet.",
						);
						return false;
					}
					player.playQueue(queue, 0);
					return true;
				} catch (cause) {
					setError(
						apiErrorMessage(cause, "The radio could not start."),
					);
					return false;
				}
			},
			() => {
				setStarting(false);
			},
		);
	};
	return { start, error, starting };
}

const MENU_WIDTH = 240;
const MENU_ITEM_CLASS =
	"w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm text-left hover:bg-accent focus:bg-accent focus:outline-none transition cursor-pointer disabled:opacity-50";

// A "More" button with what can be done with a track, album, artist or playlist: add it to
// a playlist, start a radio from it and open its album or artist. Arrow keys move between
// the entries, Escape and a click outside close the menu.
export function MusicItemMenu({
	item,
	canPlay = true,
	buttonClassName = "p-2 rounded-full hover:bg-muted transition cursor-pointer",
	iconClassName = "w-4 h-4",
}: {
	item: MusicItem;
	canPlay?: boolean;
	buttonClassName?: string;
	iconClassName?: string;
}) {
	const [open, setOpen] = useState(false);
	const [adding, setAdding] = useState(false);
	const [anchor, setAnchor] = useState<DOMRect | null>(null);
	const buttonRef = useRef<HTMLButtonElement>(null);
	const menuRef = useRef<HTMLDivElement>(null);
	const radio = useStartRadio();
	useModalDismiss({ isOpen: open, onClose: () => setOpen(false) });

	useEffect(() => {
		if (!open) return;
		const onMouseDown = (event: MouseEvent) => {
			const target = event.target as Node;
			if (
				menuRef.current?.contains(target) ||
				buttonRef.current?.contains(target)
			)
				return;
			setOpen(false);
		};
		document.addEventListener("mousedown", onMouseDown);
		menuRef.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
		return () => document.removeEventListener("mousedown", onMouseDown);
	}, [open]);

	const toggle = () => {
		setAnchor(buttonRef.current?.getBoundingClientRect() ?? null);
		setOpen((value) => !value);
	};

	const onMenuKey = (event: React.KeyboardEvent<HTMLDivElement>) => {
		if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
		event.preventDefault();
		const entries = Array.from(
			menuRef.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ??
				[],
		);
		const at = entries.indexOf(document.activeElement as HTMLElement);
		const step = event.key === "ArrowDown" ? 1 : -1;
		entries[(at + step + entries.length) % entries.length]?.focus();
	};

	const radioSeed =
		item.kind === "track"
			? { trackId: item.id }
			: item.kind === "artist"
				? { artistId: item.id }
				: null;

	const position = (() => {
		if (!anchor || typeof window === "undefined") return {};
		const left = Math.max(
			8,
			Math.min(
				anchor.right - MENU_WIDTH,
				window.innerWidth - MENU_WIDTH - 8,
			),
		);
		const below = window.innerHeight - anchor.bottom;
		return below > 260
			? { top: anchor.bottom + 4, left }
			: { bottom: window.innerHeight - anchor.top + 4, left };
	})();

	return (
		<>
			<button
				ref={buttonRef}
				type="button"
				onClick={toggle}
				aria-haspopup="menu"
				aria-expanded={open}
				aria-label={`More for ${item.title}`}
				title="More"
				className={buttonClassName}
			>
				<MoreHorizontal className={iconClassName} />
			</button>
			{open &&
				typeof document !== "undefined" &&
				createPortal(
					<div
						ref={menuRef}
						role="menu"
						aria-label={`Actions for ${item.title}`}
						onKeyDown={onMenuKey}
						className="fixed z-[70] p-1 rounded-xl border border-border bg-card text-card-foreground shadow-2xl"
						style={{ width: MENU_WIDTH, ...position }}
					>
						{canPlay && (
							<button
								role="menuitem"
								type="button"
								className={MENU_ITEM_CLASS}
								onClick={() => {
									setOpen(false);
									setAdding(true);
								}}
							>
								<ListPlus className="w-4 h-4" />
								Add to playlist
							</button>
						)}
						{canPlay && radioSeed && (
							<button
								role="menuitem"
								type="button"
								className={MENU_ITEM_CLASS}
								disabled={radio.starting}
								onClick={async () => {
									if (await radio.start(radioSeed))
										setOpen(false);
								}}
							>
								{radio.starting ? (
									<Loader2 className="w-4 h-4 animate-spin" />
								) : (
									<Radio className="w-4 h-4" />
								)}
								{item.kind === "track"
									? "Start song radio"
									: "Start artist radio"}
							</button>
						)}
						{item.kind === "track" && item.albumId && (
							<Link
								role="menuitem"
								href={`/music/album/${item.albumId}`}
								className={MENU_ITEM_CLASS}
								onClick={() => setOpen(false)}
							>
								<Disc3 className="w-4 h-4" />
								Go to album
							</Link>
						)}
						{(item.kind === "track" || item.kind === "album") &&
							item.artistId && (
								<Link
									role="menuitem"
									href={`/music/artist/${item.artistId}`}
									className={MENU_ITEM_CLASS}
									onClick={() => setOpen(false)}
								>
									<User className="w-4 h-4" />
									Go to artist
								</Link>
							)}
						{radio.error && (
							<p
								role="alert"
								className="px-3 py-2 text-sm text-destructive"
							>
								{radio.error}
							</p>
						)}
					</div>,
					document.body,
				)}
			{adding && (
				<AddToPlaylistDialog
					item={item}
					onClose={() => setAdding(false)}
				/>
			)}
		</>
	);
}

// Picks a playlist the profile may change, or makes a new one, and adds the item's tracks.
export function AddToPlaylistDialog({
	item,
	onClose,
}: {
	item: MusicItem;
	onClose: () => void;
}) {
	const queryClient = useQueryClient();
	const { data, isLoading } = usePlaylists();
	const [busy, setBusy] = useState(false);
	const [result, setResult] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [newName, setNewName] = useState("");
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		disabled: busy,
	});

	// Smart playlists fill themselves, and a playlist is not added to itself.
	const targets: PlaylistSummary[] = [
		...(data?.own ?? []),
		...(data?.shared ?? []),
	].filter(
		(playlist) =>
			playlist.canEdit &&
			playlist.kind === "manual" &&
			!(item.kind === "playlist" && playlist.id === item.id),
	);

	const finish = (name: string, added: number, skipped: number) => {
		const parts = [
			added === 1
				? `Added 1 song to ${name}.`
				: `Added ${added} songs to ${name}.`,
		];
		if (skipped > 0)
			parts.push(
				skipped === 1
					? "1 song was already there."
					: `${skipped} songs were already there.`,
			);
		setResult(parts.join(" "));
		queryClient.invalidateQueries({ queryKey: [MUSIC_LIBRARY_KEY] });
	};

	const addTo = async (playlist: PlaylistSummary) => {
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const answer = await addToPlaylist(
						playlist.id,
						playlistSourceOf(item),
					);
					finish(
						playlist.name,
						answer?.added ?? 0,
						answer?.skipped ?? 0,
					);
				} catch (cause) {
					setError(
						apiErrorMessage(cause, "The songs could not be added."),
					);
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	const createAndAdd = async (event: FormEvent) => {
		event.preventDefault();
		const name = newName.trim();
		if (!name) return;
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const created = await createPlaylist({
						name,
						kind: "manual",
						visibility: "private",
					});
					const answer = await addToPlaylist(
						created.id,
						playlistSourceOf(item),
					);
					setNewName("");
					finish(name, answer?.added ?? 0, answer?.skipped ?? 0);
				} catch (cause) {
					setError(
						apiErrorMessage(
							cause,
							"The playlist could not be made.",
						),
					);
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	// It renders outside the row that opened it, which would clip it.
	return createPortal(
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={`Add ${item.title} to a playlist`}
				className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6 space-y-4 max-h-[90vh] overflow-y-auto"
			>
				<div className="flex items-start gap-3">
					<ListMusic className="w-6 h-6 text-primary flex-shrink-0" />
					<div className="flex-1 min-w-0">
						<h2 className="text-xl font-bold">Add to playlist</h2>
						<p className="text-sm text-muted-foreground truncate">
							{item.title}
						</p>
					</div>
					<button
						type="button"
						onClick={onClose}
						aria-label="Close"
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				{isLoading ? (
					<div className="flex justify-center py-6">
						<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
					</div>
				) : targets.length === 0 ? (
					<p className="text-sm text-muted-foreground">
						No playlists to add to yet. Make one below.
					</p>
				) : (
					<ul
						className="space-y-1 overflow-y-auto"
						style={{ maxHeight: 280 }}
						aria-label="Playlists"
					>
						{targets.map((playlist) => (
							<li key={playlist.id}>
								<button
									type="button"
									disabled={busy}
									onClick={() => void addTo(playlist)}
									className="w-full flex items-center gap-3 px-3 py-2 rounded-lg text-left hover:bg-accent transition cursor-pointer disabled:opacity-50"
								>
									<ListMusic className="w-4 h-4 text-muted-foreground flex-shrink-0" />
									<span className="flex-1 min-w-0 truncate font-medium">
										{playlist.name}
									</span>
									<span className="text-xs text-muted-foreground">
										{playlist.trackCount === 1
											? "1 song"
											: `${playlist.trackCount} songs`}
									</span>
								</button>
							</li>
						))}
					</ul>
				)}
				<form onSubmit={createAndAdd} className="flex gap-2">
					<input
						value={newName}
						onChange={(event) => setNewName(event.target.value)}
						placeholder="New playlist name"
						aria-label="New playlist name"
						maxLength={200}
						className="flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
					/>
					<button
						type="submit"
						disabled={busy || !newName.trim()}
						className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
					>
						<Plus className="w-4 h-4" />
						Create
					</button>
				</form>
				{result && (
					<p role="status" className="text-sm text-green-400">
						{result}
					</p>
				)}
				{error && (
					<p role="alert" className="text-sm text-destructive">
						{error}
					</p>
				)}
			</div>
		</div>,
		document.body,
	);
}
