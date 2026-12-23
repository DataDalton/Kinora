"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import Link from "next/link";
import Image from "next/image";
import type { LucideIcon } from "lucide-react";
import { Film, Tv, Sparkles, Music2 } from "lucide-react";
import PageHeader from "@/components/PageHeader";
import SetupCard from "@/components/SetupCard";
import { LoadError } from "@/components/ListState";
import StartInWatchModeRedirect from "@/components/watch/StartInWatchModeRedirect";
import { usePermissions } from "@/contexts/PermissionContext";
import { mediaItemPath, mediaTypeIcon, useMediaTypes } from "@/lib/mediaTypes";
import { pageWidthClass, posterGridStyle } from "@/lib/pageLayout";
import { PLACEHOLDER_POSTER, posterUrl } from "@/lib/posterUrl";

interface RecentItem {
	id: number;
	title: string;
	poster_path?: string | null;
	cover_xl?: string | null;
	created_at: string;
	mediaType: "movie" | "show" | "anime" | "album";
}

interface Library {
	id: "movies" | "shows" | "anime" | "music";
	label: string;
	icon: LucideIcon;
	// The list whose total is the library's count.
	countPath: string;
	// The list its newest titles come from, and the field of the answer holding them.
	recentPath: string;
	recentField: string;
	mediaType: RecentItem["mediaType"];
}

const LIBRARIES: Library[] = [
	{
		id: "movies",
		label: "Movies",
		icon: Film,
		countPath: "/movies",
		recentPath: "/movies",
		recentField: "movies",
		mediaType: "movie",
	},
	{
		id: "shows",
		label: "TV Shows",
		icon: Tv,
		countPath: "/shows",
		recentPath: "/shows",
		recentField: "shows",
		mediaType: "show",
	},
	{
		id: "anime",
		label: "Anime",
		icon: Sparkles,
		countPath: "/anime",
		recentPath: "/anime",
		recentField: "anime",
		mediaType: "anime",
	},
	{
		id: "music",
		label: "Music",
		icon: Music2,
		countPath: "/music/artists",
		recentPath: "/music/albums",
		recentField: "albums",
		mediaType: "album",
	},
];

const RECENT_LIMIT = 12;

// The newest titles of one library. Movies are always listed newest first, so their list
// takes no sort.
async function recentOf(library: Library): Promise<RecentItem[]> {
	const response = await api.get(library.recentPath, {
		params: {
			limit: RECENT_LIMIT,
			page: 1,
			...(library.id === "movies" ? {} : { sort: "added" }),
		},
	});
	return (response.data[library.recentField] ?? []).map((item: any) => ({
		...item,
		mediaType: library.mediaType,
	}));
}

// The newest titles over every library. One library that fails leaves the others showing.
async function recentAcross(libraries: Library[]): Promise<RecentItem[]> {
	const answers = await Promise.allSettled(libraries.map(recentOf));
	const failed = answers.find((answer) => answer.status === "rejected");
	if (failed && answers.every((answer) => answer.status === "rejected"))
		throw failed.reason;
	return answers
		.flatMap((answer) =>
			answer.status === "fulfilled" ? answer.value : [],
		)
		.sort(
			(a, b) =>
				new Date(b.created_at).getTime() -
				new Date(a.created_at).getTime(),
		)
		.slice(0, RECENT_LIMIT);
}

function LibraryCard({ library }: { library: Library }) {
	const { data: count, isError } = useQuery({
		queryKey: ["stats", library.id],
		queryFn: async () => {
			const response = await api.get(library.countPath, {
				params: { limit: 1 },
			});
			return response.data.total as number;
		},
	});
	const Icon = library.icon;
	return (
		<Link
			href={`/${library.id}`}
			className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6 hover:shadow-lg hover:border-primary/50 transition"
		>
			<div className="flex items-center justify-between">
				<div>
					<p className="text-muted-foreground text-sm">
						{library.label}
					</p>
					{isError ? (
						<p className="text-sm font-medium text-destructive">
							Couldn&apos;t load
						</p>
					) : (
						<p className="text-3xl font-bold">
							{count?.toLocaleString() ?? "..."}
						</p>
					)}
				</div>
				<Icon className="w-10 h-10 text-muted-foreground" />
			</div>
		</Link>
	);
}

export default function HomePage() {
	const { canView, loading: permissionsLoading } = usePermissions();
	const libraries = permissionsLoading
		? []
		: LIBRARIES.filter((library) => canView(library.id));

	const { data: mediaCatalog } = useMediaTypes();
	const {
		data: recentItems,
		isError,
		error,
		isFetching,
		refetch,
	} = useQuery({
		queryKey: ["recent-all", libraries.map((library) => library.id)],
		queryFn: () => recentAcross(libraries),
		enabled: !permissionsLoading,
	});

	const getPosterUrl = (item: RecentItem) =>
		posterUrl(
			item.mediaType === "album" ? item.cover_xl : item.poster_path,
		) ?? PLACEHOLDER_POSTER;

	const getMediaIcon = (mediaType: string) => {
		const Icon = mediaTypeIcon(mediaType);
		return <Icon className="w-3 h-3" />;
	};

	const getMediaLink = (item: RecentItem) =>
		mediaItemPath(mediaCatalog, item.mediaType, item.id) ?? "#";

	return (
		<div className="min-h-screen">
			<StartInWatchModeRedirect />
			<PageHeader
				width="wide"
				title="Dashboard"
				description="Overview of your media library"
				gradientFrom="indigo-600/10"
				gradientVia="purple-600/10"
				gradientTo="pink-600/10"
			/>

			{/* Content Section */}
			<div className={`${pageWidthClass("wide")} py-8`}>
				<SetupCard />
				<div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6 mb-8">
					{libraries.map((library) => (
						<LibraryCard key={library.id} library={library} />
					))}
				</div>

				{isError && !recentItems && (
					<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border">
						<LoadError
							what="recently added titles"
							error={error}
							onRetry={() => refetch()}
							isRetrying={isFetching}
						/>
					</div>
				)}

				{recentItems && recentItems.length > 0 && (
					<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6">
						<h2 className="text-2xl font-bold mb-4">
							Recently Added
						</h2>
						<div className="grid gap-4" style={posterGridStyle}>
							{recentItems.map((item) => (
								<Link
									key={`${item.mediaType}-${item.id}`}
									href={getMediaLink(item)}
									className="bg-card/50 rounded-lg overflow-hidden border border-border hover:shadow-lg hover:border-primary/50 transition"
								>
									<div className="relative aspect-2/3">
										<Image
											src={getPosterUrl(item)}
											alt={item.title}
											fill
											sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 20vw"
											className="object-cover"
										/>
										<div className="absolute top-2 left-2 px-1.5 py-0.5 bg-background/80 rounded text-xs flex items-center gap-1">
											{getMediaIcon(item.mediaType)}
										</div>
									</div>
									<div className="p-2">
										<p className="text-sm font-medium truncate">
											{item.title}
										</p>
									</div>
								</Link>
							))}
						</div>
					</div>
				)}

				{recentItems && recentItems.length === 0 && (
					<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-12 text-center">
						<h2 className="text-2xl font-bold mb-4">
							Welcome to Kinora!
						</h2>
						<p className="text-muted-foreground mb-6">
							Start by adding movies, TV shows, anime, or music to
							your library
						</p>
						<div className="flex justify-center gap-4">
							<Link
								href="/search"
								className="px-6 py-3 bg-primary text-primary-foreground rounded hover:opacity-90"
							>
								Add Media
							</Link>
							<Link
								href="/discover"
								className="px-6 py-3 bg-secondary text-secondary-foreground rounded hover:opacity-90"
							>
								Discover Content
							</Link>
						</div>
					</div>
				)}
			</div>
		</div>
	);
}
