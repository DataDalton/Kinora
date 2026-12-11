"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
	FileUp,
	Lock,
	Plus,
	Sparkles,
	Users,
	UsersRound,
	Wand2,
} from "lucide-react";
import PageHeader from "@/components/PageHeader";
import { usePermissions } from "@/contexts/PermissionContext";
import { pageWidthClass, posterGridStyle } from "@/lib/pageLayout";
import {
	listAutoPlaylists,
	mixHref,
	MUSIC_LIBRARY_KEY,
	type MixSummary,
	type PlaylistKind,
	type PlaylistSummary,
} from "@/lib/api/musicLibrary";
import { CoverCollage, MusicNav } from "@/components/music/MusicNav";
import { usePlaylists } from "@/components/music/MusicActions";
import PlaylistEditor from "@/components/music/PlaylistEditor";
import PlaylistImportDialog from "@/components/music/PlaylistImportDialog";

const ACTION_CLASS =
	"flex items-center gap-2 px-4 py-2 bg-card border-2 border-border text-foreground rounded-lg hover:bg-accent transition font-medium whitespace-nowrap cursor-pointer";

function songCount(count: number): string {
	return count === 1 ? "1 song" : `${count} songs`;
}

const VISIBILITY_ICONS = {
	private: Lock,
	shared: Users,
	collaborative: UsersRound,
} as const;

const VISIBILITY_LABELS = {
	private: "Only you",
	shared: "Shared",
	collaborative: "Collaborative",
} as const;

function PlaylistCard({ playlist }: { playlist: PlaylistSummary }) {
	const Icon = VISIBILITY_ICONS[playlist.visibility] ?? Lock;
	return (
		<Link
			href={`/music/playlists/${playlist.id}`}
			className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden hover:shadow-lg hover:border-primary/50 transition"
		>
			<CoverCollage
				urls={playlist.coverUrls ?? []}
				label={playlist.name}
			/>
			<div className="p-3 space-y-1">
				<div className="flex items-center gap-1.5">
					{playlist.kind === "smart" && (
						<Sparkles
							className="w-4 h-4 text-primary shrink-0"
							aria-label="Smart playlist"
						/>
					)}
					<h3
						className="font-semibold text-sm truncate flex-1"
						title={playlist.name}
					>
						{playlist.name}
					</h3>
				</div>
				<p className="text-xs text-muted-foreground truncate">
					{songCount(playlist.trackCount)}
					{!playlist.isOwner &&
						` · ${playlist.owner.profileName ?? playlist.owner.username}`}
				</p>
				<p className="flex items-center gap-1 text-xs text-muted-foreground">
					<Icon className="w-3 h-3" />
					{VISIBILITY_LABELS[playlist.visibility]}
				</p>
			</div>
		</Link>
	);
}

function MixCard({ mix }: { mix: MixSummary }) {
	return (
		<Link
			href={mixHref(mix)}
			className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden hover:shadow-lg hover:border-primary/50 transition"
		>
			<CoverCollage urls={mix.coverUrls ?? []} label={mix.name} />
			<div className="p-3">
				<h3 className="font-semibold text-sm truncate" title={mix.name}>
					{mix.name}
				</h3>
				<p className="text-xs text-muted-foreground">
					{songCount(mix.trackCount)}
				</p>
			</div>
		</Link>
	);
}

function Section({
	title,
	children,
}: {
	title: string;
	children: React.ReactNode;
}) {
	return (
		<section aria-label={title} className="space-y-3">
			<h2 className="text-xl font-bold">{title}</h2>
			<div className="grid gap-4" style={posterGridStyle}>
				{children}
			</div>
		</section>
	);
}

// Playlists of the profile, playlists others share, and the automatic playlists and mixes
// the server makes from what the profile plays.
export default function PlaylistsPage() {
	const router = useRouter();
	const queryClient = useQueryClient();
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("music.play");
	const playlists = usePlaylists(canPlay);
	const mixes = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "auto-playlists"],
		queryFn: listAutoPlaylists,
		enabled: canPlay,
		staleTime: 60 * 1000,
	});
	const [creating, setCreating] = useState<PlaylistKind | null>(null);
	const [importing, setImporting] = useState(false);

	const own = playlists.data?.own ?? [];
	const shared = playlists.data?.shared ?? [];
	const auto = (mixes.data?.playlists ?? []).filter(
		(mix) => (mix.group ?? "auto") === "auto",
	);
	const generated = (mixes.data?.playlists ?? []).filter(
		(mix) => mix.group === "mix",
	);
	const moods = mixes.data?.moods ?? [];
	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: [MUSIC_LIBRARY_KEY] });

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Playlists and mixes"
				description="Your playlists, the ones shared with you and mixes made from what you play"
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8 space-y-10`}>
				<div>
					<MusicNav />
					{canPlay && (
						<div className="flex gap-2 flex-wrap">
							<button
								type="button"
								onClick={() => setCreating("manual")}
								className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
							>
								<Plus className="w-4 h-4" />
								New playlist
							</button>
							<button
								type="button"
								onClick={() => setCreating("smart")}
								className={ACTION_CLASS}
							>
								<Wand2 className="w-4 h-4" />
								New smart playlist
							</button>
							<button
								type="button"
								onClick={() => setImporting(true)}
								className={ACTION_CLASS}
							>
								<FileUp className="w-4 h-4" />
								Import M3U
							</button>
						</div>
					)}
				</div>

				{!canPlay ? (
					<p className="text-muted-foreground">
						Your account cannot play music, so it has no playlists.
					</p>
				) : playlists.isLoading ? (
					<p className="text-center py-12">Loading playlists...</p>
				) : (
					<>
						{own.length > 0 ? (
							<Section title="Your playlists">
								{own.map((playlist) => (
									<PlaylistCard
										key={playlist.id}
										playlist={playlist}
									/>
								))}
							</Section>
						) : (
							<p className="text-muted-foreground">
								No playlists yet. Make one, or add songs from
								the menu on any track, album or artist.
							</p>
						)}
						{shared.length > 0 && (
							<Section title="Shared with you">
								{shared.map((playlist) => (
									<PlaylistCard
										key={playlist.id}
										playlist={playlist}
									/>
								))}
							</Section>
						)}
					</>
				)}

				{auto.length > 0 && (
					<Section title="Made for you">
						{auto.map((mix) => (
							<MixCard key={mix.key} mix={mix} />
						))}
					</Section>
				)}
				{generated.length > 0 && (
					<Section title="Decades and daily mixes">
						{generated.map((mix) => (
							<MixCard key={mix.key} mix={mix} />
						))}
					</Section>
				)}
				{moods.length > 0 && (
					<Section title="Moods">
						{moods.map((mix) => (
							<MixCard key={mix.key} mix={mix} />
						))}
					</Section>
				)}
			</div>

			{creating && (
				<PlaylistEditor
					playlist={null}
					initialKind={creating}
					onClose={() => setCreating(null)}
					onDone={(saved) => {
						setCreating(null);
						refresh();
						router.push(`/music/playlists/${saved.id}`);
					}}
				/>
			)}
			{importing && (
				<PlaylistImportDialog
					onClose={() => setImporting(false)}
					onImported={refresh}
				/>
			)}
		</div>
	);
}
