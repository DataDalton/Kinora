"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
	ArrowLeft,
	Download,
	Loader2,
	Lock,
	Pencil,
	Shuffle,
	Sparkles,
	Trash2,
	Users,
	UsersRound,
} from "lucide-react";
import PageHeader from "@/components/PageHeader";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { usePermissions } from "@/contexts/PermissionContext";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import { apiErrorMessage } from "@/lib/apiError";
import { formatRuntime } from "@/lib/format";
import { pageWidthClass } from "@/lib/pageLayout";
import {
	deletePlaylist,
	exportPlaylist,
	getPlaylist,
	moveInPlaylist,
	MUSIC_LIBRARY_KEY,
	playableQueue,
	playlistTracks,
	removeFromPlaylist,
	type PlaylistDetail,
	type PlaylistEntry,
} from "@/lib/api/musicLibrary";
import {
	CoverCollage,
	MusicNav,
	PlayAllButton,
} from "@/components/music/MusicNav";
import { MusicItemMenu } from "@/components/music/MusicActions";
import PlaylistEditor from "@/components/music/PlaylistEditor";
import TrackList, { movedEntries } from "@/components/music/TrackList";
import { withCleanup } from "@/lib/withCleanup";

type PathStyle = "absolute" | "relative";

const PATH_OPTIONS: SelectOption<PathStyle>[] = [
	{
		value: "relative",
		label: "Paths from the music folder",
		description: "For players that open the library folder.",
	},
	{
		value: "absolute",
		label: "Full paths",
		description: "For players on the server itself.",
	},
];

const ACTION_CLASS =
	"flex items-center gap-2 px-4 py-2 bg-card border-2 border-border text-foreground rounded-lg hover:bg-accent transition font-medium whitespace-nowrap cursor-pointer disabled:opacity-50";

const VISIBILITY = {
	private: { icon: Lock, label: "Only you" },
	shared: { icon: Users, label: "Shared" },
	collaborative: { icon: UsersRound, label: "Collaborative" },
} as const;

function shuffled<T>(items: T[]): T[] {
	const copy = [...items];
	for (let index = copy.length - 1; index > 0; index--) {
		const swap = Math.floor(Math.random() * (index + 1));
		[copy[index], copy[swap]] = [copy[swap], copy[index]];
	}
	return copy;
}

function downloadBlob(blob: Blob, fileName: string) {
	const url = URL.createObjectURL(blob);
	const link = document.createElement("a");
	link.href = url;
	link.download = fileName;
	document.body.appendChild(link);
	link.click();
	link.remove();
	URL.revokeObjectURL(url);
}

// One playlist with its songs. Owners and collaborators reorder by dragging, with Alt and
// the arrow keys or with the move buttons, and remove songs. The owner edits and deletes it.
export default function PlaylistPage() {
	const params = useParams<{ id: string }>();
	const id = Number(params?.id);
	const router = useRouter();
	const queryClient = useQueryClient();
	const player = useMusicPlayer();
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("music.play");
	const queryKey = [MUSIC_LIBRARY_KEY, "playlist", id];
	const { data, isLoading, error } = useQuery({
		queryKey,
		queryFn: () => getPlaylist(id),
		enabled: Number.isFinite(id),
	});
	const [editing, setEditing] = useState(false);
	const [confirmDelete, setConfirmDelete] = useState(false);
	const [pathStyle, setPathStyle] = useState<PathStyle>("relative");
	const [busy, setBusy] = useState(false);
	const [notice, setNotice] = useState<string | null>(null);

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: [MUSIC_LIBRARY_KEY] });

	if (isLoading)
		return (
			<div className="flex min-h-[60vh] items-center justify-center">
				<Loader2 className="w-8 h-8 animate-spin text-primary" />
			</div>
		);
	if (error || !data)
		return (
			<div
				className={`${pageWidthClass("wide")} py-16 text-center space-y-4`}
			>
				<p className="text-muted-foreground">
					{apiErrorMessage(
						error,
						"This playlist could not be found.",
					)}
				</p>
				<Link
					href="/music/playlists"
					className="inline-flex items-center gap-2 px-4 py-2 bg-card border-2 border-border rounded-lg hover:bg-accent transition font-medium"
				>
					<ArrowLeft className="w-4 h-4" />
					All playlists
				</Link>
			</div>
		);

	const playlist: PlaylistDetail = data;
	const manual = playlist.kind === "manual";
	const entries = manual ? (playlist.tracks as PlaylistEntry[]) : [];
	const tracks = playlistTracks(playlist);
	const canEditSongs = manual && playlist.canEdit;
	const Visibility = VISIBILITY[playlist.visibility] ?? VISIBILITY.private;

	const move = async (from: number, to: number) => {
		if (to < 0 || to >= entries.length || from === to) return;
		const entry = entries[from];
		queryClient.setQueryData<PlaylistDetail>(queryKey, {
			...playlist,
			tracks: movedEntries(entries, from, to),
		});
		try {
			await moveInPlaylist(playlist.id, entry.entryId, to);
		} catch (cause) {
			setNotice(apiErrorMessage(cause, "The song could not be moved."));
		}
		queryClient.invalidateQueries({ queryKey });
	};

	const remove = async (index: number) => {
		const entry = entries[index];
		if (!entry) return;
		queryClient.setQueryData<PlaylistDetail>(queryKey, {
			...playlist,
			tracks: entries.filter((_, position) => position !== index),
			trackCount: Math.max(playlist.trackCount - 1, 0),
		});
		try {
			await removeFromPlaylist(playlist.id, [entry.entryId]);
		} catch (cause) {
			setNotice(apiErrorMessage(cause, "The song could not be removed."));
		}
		refresh();
	};

	const exportFile = async () => {
		setBusy(true);
		setNotice(null);
		await withCleanup(
			async () => {
				try {
					const blob = await exportPlaylist(playlist.id, pathStyle);
					downloadBlob(blob, `${playlist.name}.m3u8`);
				} catch (cause) {
					setNotice(
						apiErrorMessage(
							cause,
							"The playlist could not be exported.",
						),
					);
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	const removePlaylist = async () => {
		setConfirmDelete(false);
		try {
			await deletePlaylist(playlist.id);
			refresh();
			router.push("/music/playlists");
		} catch (cause) {
			setNotice(
				apiErrorMessage(cause, "The playlist could not be deleted."),
			);
		}
	};

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title={playlist.name}
				description={
					playlist.isOwner
						? playlist.kind === "smart"
							? "Smart playlist"
							: "Playlist"
						: `Playlist by ${playlist.owner.profileName ?? playlist.owner.username}`
				}
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
			>
				<Link
					href="/music/playlists"
					className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium"
				>
					<ArrowLeft className="w-4 h-4" />
					All playlists
				</Link>
			</PageHeader>
			<div className={`${pageWidthClass("wide")} py-8 space-y-6`}>
				<MusicNav />
				<div className="flex flex-col md:flex-row gap-6">
					<div
						className="rounded-lg overflow-hidden border-2 border-border flex-shrink-0"
						style={{ width: 220, maxWidth: "100%" }}
					>
						<CoverCollage
							urls={playlist.coverUrls ?? []}
							label={playlist.name}
						/>
					</div>
					<div className="flex-1 min-w-0 space-y-3">
						<div className="flex items-center gap-2">
							{playlist.kind === "smart" && (
								<Sparkles className="w-5 h-5 text-primary" />
							)}
							<h2 className="text-2xl font-bold truncate">
								{playlist.name}
							</h2>
						</div>
						{playlist.description && (
							<p className="text-muted-foreground">
								{playlist.description}
							</p>
						)}
						<p className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
							<span>
								{playlist.trackCount === 1
									? "1 song"
									: `${playlist.trackCount} songs`}
							</span>
							{playlist.durationSeconds > 0 && (
								<span>
									{formatRuntime(
										playlist.durationSeconds / 60,
									)}
								</span>
							)}
							<span className="flex items-center gap-1">
								<Visibility.icon className="w-4 h-4" />
								{Visibility.label}
							</span>
						</p>
						<div className="flex flex-wrap gap-2">
							{canPlay && <PlayAllButton tracks={tracks} />}
							{canPlay && (
								<button
									type="button"
									className={ACTION_CLASS}
									disabled={
										playableQueue(tracks).length === 0
									}
									onClick={() =>
										player.playQueue(
											shuffled(playableQueue(tracks)),
											0,
										)
									}
								>
									<Shuffle className="w-4 h-4" />
									Shuffle
								</button>
							)}
							{playlist.isOwner && (
								<button
									type="button"
									className={ACTION_CLASS}
									onClick={() => setEditing(true)}
								>
									<Pencil className="w-4 h-4" />
									Edit
								</button>
							)}
							<div className="flex flex-wrap gap-2 items-center">
								<div style={{ width: 240, maxWidth: "100%" }}>
									<SelectDropdown
										value={pathStyle}
										options={PATH_OPTIONS}
										onChange={setPathStyle}
										ariaLabel="Paths in the exported file"
										menuWidth={280}
									/>
								</div>
								<button
									type="button"
									className={ACTION_CLASS}
									onClick={() => void exportFile()}
									disabled={busy}
								>
									{busy ? (
										<Loader2 className="w-4 h-4 animate-spin" />
									) : (
										<Download className="w-4 h-4" />
									)}
									Export M3U
								</button>
							</div>
							{playlist.isOwner && (
								<button
									type="button"
									className="flex items-center gap-2 px-4 py-2 bg-destructive text-destructive-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
									onClick={() => setConfirmDelete(true)}
								>
									<Trash2 className="w-4 h-4" />
									Delete
								</button>
							)}
							{canPlay && (
								<MusicItemMenu
									item={{
										kind: "playlist",
										id: playlist.id,
										title: playlist.name,
									}}
									buttonClassName={ACTION_CLASS}
								/>
							)}
						</div>
						{notice && (
							<p
								role="alert"
								className="text-sm text-destructive"
							>
								{notice}
							</p>
						)}
						{canEditSongs && tracks.length > 1 && (
							<p className="text-xs text-muted-foreground">
								Drag songs to reorder them, or focus a song and
								press Alt with the up or down arrow.
							</p>
						)}
					</div>
				</div>

				<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden">
					<TrackList
						tracks={tracks}
						label={`Songs of ${playlist.name}`}
						canPlay={canPlay}
						onMove={canEditSongs ? move : undefined}
						onRemove={canEditSongs ? remove : undefined}
						emptyText={
							playlist.kind === "smart"
								? "No songs match these rules right now."
								: "No songs yet. Add some from the menu on any track, album or artist."
						}
					/>
				</div>
			</div>

			{editing && (
				<PlaylistEditor
					playlist={playlist}
					onClose={() => setEditing(false)}
					onDone={() => {
						setEditing(false);
						refresh();
					}}
				/>
			)}
			<ConfirmModal
				isOpen={confirmDelete}
				title="Delete this playlist?"
				message={`${playlist.name} is removed for everyone it is shared with. The songs stay in the library.`}
				confirmText="Delete"
				variant="danger"
				onConfirm={() => void removePlaylist()}
				onCancel={() => setConfirmDelete(false)}
			/>
		</div>
	);
}
