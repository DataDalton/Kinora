"use client";

import { useQuery } from "@tanstack/react-query";
import {
	ChevronRight,
	Folder,
	FolderOpen,
	HardDrive,
	Loader2,
} from "lucide-react";
import PageHeader from "@/components/PageHeader";
import { usePermissions } from "@/contexts/PermissionContext";
import { apiErrorMessage } from "@/lib/apiError";
import { pageWidthClass } from "@/lib/pageLayout";
import { replaceAddressSearch, useAddressSearch } from "@/lib/useAddressSearch";
import {
	browseFolder,
	getFolderRoots,
	MUSIC_LIBRARY_KEY,
} from "@/lib/api/musicLibrary";
import { MusicNav, PlayAllButton } from "@/components/music/MusicNav";
import TrackList from "@/components/music/TrackList";

const ROW_CLASS =
	"w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-accent/30 focus:bg-accent focus:outline-none transition cursor-pointer";

function songCount(count: number): string {
	return count === 1 ? "1 song" : `${count} songs`;
}

// The music library by its real folders, from each music root folder down to the songs.
// The open folder is kept in the address, so it can be shared and reloaded.
export default function MusicFoldersPage() {
	const search = useAddressSearch();
	const path = new URLSearchParams(search).get("path") ?? "";
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("music.play");
	const open = (next: string | null) =>
		replaceAddressSearch(
			next ? `?${new URLSearchParams({ path: next }).toString()}` : "",
		);

	const roots = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "folder-roots"],
		queryFn: getFolderRoots,
		enabled: !path,
	});
	const listing = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "folder", path],
		queryFn: () => browseFolder(path),
		enabled: Boolean(path),
	});
	const loading = path ? listing.isLoading : roots.isLoading;
	const error = path ? listing.error : roots.error;
	const folder = listing.data;

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Folders"
				description="Your music by the folders it is stored in"
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8 space-y-6`}>
				<MusicNav />
				{path && folder && (
					<nav
						aria-label="Folder path"
						className="flex flex-wrap items-center gap-1 text-sm"
					>
						<button
							type="button"
							onClick={() => open(null)}
							className="px-2 py-1 rounded hover:bg-accent transition cursor-pointer"
						>
							All folders
						</button>
						<ChevronRight className="w-4 h-4 text-muted-foreground" />
						{folder.parent && folder.path !== folder.root.path && (
							<>
								<button
									type="button"
									onClick={() => open(folder.parent)}
									className="px-2 py-1 rounded hover:bg-accent transition cursor-pointer"
								>
									Up one folder
								</button>
								<ChevronRight className="w-4 h-4 text-muted-foreground" />
							</>
						)}
						<span className="px-2 py-1 font-medium break-all">
							{folder.name}
						</span>
					</nav>
				)}
				{loading ? (
					<div className="flex justify-center py-12">
						<Loader2 className="w-8 h-8 animate-spin text-primary" />
					</div>
				) : error ? (
					<p role="alert" className="text-destructive">
						{apiErrorMessage(
							error,
							"This folder could not be read.",
						)}
					</p>
				) : !path ? (
					<ul
						aria-label="Music folders"
						className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden divide-y divide-border"
					>
						{(roots.data ?? []).length === 0 && (
							<li className="p-6 text-muted-foreground">
								No music folders are set up yet.
							</li>
						)}
						{(roots.data ?? []).map((root) => (
							<li key={root.id}>
								<button
									type="button"
									onClick={() => open(root.path)}
									className={ROW_CLASS}
								>
									<HardDrive className="w-5 h-5 text-primary flex-shrink-0" />
									<span className="flex-1 min-w-0">
										<span className="block font-medium truncate">
											{root.name}
										</span>
										<span className="block text-xs text-muted-foreground truncate">
											{root.path}
										</span>
									</span>
									<span className="text-sm text-muted-foreground">
										{songCount(root.trackCount)}
									</span>
								</button>
							</li>
						))}
					</ul>
				) : folder ? (
					<>
						{folder.folders.length > 0 && (
							<ul
								aria-label="Folders"
								className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden divide-y divide-border"
							>
								{folder.folders.map((entry) => (
									<li key={entry.path}>
										<button
											type="button"
											onClick={() => open(entry.path)}
											className={ROW_CLASS}
										>
											<Folder className="w-5 h-5 text-primary flex-shrink-0" />
											<span className="flex-1 min-w-0 font-medium truncate">
												{entry.name}
											</span>
											<span className="text-sm text-muted-foreground">
												{songCount(entry.trackCount)}
											</span>
										</button>
									</li>
								))}
							</ul>
						)}
						{folder.tracks.length > 0 && (
							<section
								aria-label="Songs in this folder"
								className="space-y-3"
							>
								<div className="flex items-center gap-3">
									<FolderOpen className="w-5 h-5 text-muted-foreground" />
									<h2 className="text-xl font-bold flex-1">
										Songs here
									</h2>
									{canPlay && (
										<PlayAllButton tracks={folder.tracks} />
									)}
								</div>
								<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden">
									<TrackList
										tracks={folder.tracks}
										label={`Songs in ${folder.name}`}
										canPlay={canPlay}
										albumNumbers
									/>
								</div>
							</section>
						)}
						{folder.folders.length === 0 &&
							folder.tracks.length === 0 && (
								<p className="text-muted-foreground">
									This folder holds no songs.
								</p>
							)}
					</>
				) : null}
			</div>
		</div>
	);
}
