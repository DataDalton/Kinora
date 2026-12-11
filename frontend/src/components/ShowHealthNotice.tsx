"use client";

import { type CSSProperties, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronRight } from "lucide-react";
import { api } from "@/lib/api";

interface HealthEpisode {
	id: number;
	seasonNumber: number;
	episodeNumber: number;
	title: string | null;
	how?: string | null;
}

export interface ShowHealthReport {
	folder: string | null;
	unmatchedFiles: string[];
	matchedByTitleOrPart: HealthEpisode[];
}

// Shares the seasons query family, so refreshing or rescanning the show refetches the report.
export function showHealthKey(showId: number) {
	return ["show-seasons", showId, "health"] as const;
}

const episodeCode = (episode: HealthEpisode) =>
	`S${String(episode.seasonNumber).padStart(2, "0")}E${String(episode.episodeNumber).padStart(2, "0")}`;

const episodeLabel = (episode: HealthEpisode) =>
	episode.title
		? `${episodeCode(episode)} ${episode.title}`
		: episodeCode(episode);

const plural = (count: number, one: string, many: string) =>
	`${count} ${count === 1 ? one : many}`;

// How many entries each group lists before the rest is summed up.
const SHOWN_PER_GROUP = 8;

function Group({ heading, items }: { heading: string; items: string[] }) {
	if (items.length === 0) return null;
	const shown = items.slice(0, SHOWN_PER_GROUP);
	const rest = items.length - shown.length;
	return (
		<div className="space-y-1">
			<p className="text-sm font-medium">{heading}</p>
			<ul className="text-xs text-muted-foreground space-y-0.5">
				{shown.map((item) => (
					<li key={item} className="truncate">
						{item}
					</li>
				))}
				{rest > 0 && <li>{plural(rest, "more", "more")}</li>}
			</ul>
		</div>
	);
}

// The "Needs attention" line of a show's Manage page. It only reports, and changes no file.
// Episodes without a file are left to the season rows, which already count them.
// Renders nothing while nothing needs attention, so it takes no room in the page grid.
export default function ShowHealthNotice({
	showId,
	style,
}: {
	showId: number;
	style?: CSSProperties;
}) {
	const [open, setOpen] = useState(false);
	const { data } = useQuery({
		queryKey: showHealthKey(showId),
		queryFn: async () =>
			(await api.get(`/shows/${showId}/health`)).data as ShowHealthReport,
	});
	if (!data) return null;

	const parts = [
		data.unmatchedFiles.length > 0 &&
			plural(
				data.unmatchedFiles.length,
				"file matches no episode",
				"files match no episode",
			),
		data.matchedByTitleOrPart.length > 0 &&
			plural(
				data.matchedByTitleOrPart.length,
				"episode matched by title or part",
				"episodes matched by title or part",
			),
	].filter(Boolean) as string[];
	if (parts.length === 0) return null;

	return (
		<div
			className="bg-muted/30 rounded-lg border border-border"
			style={style}
		>
			<button
				type="button"
				onClick={() => setOpen(!open)}
				className="w-full flex items-center gap-2 p-4 text-left cursor-pointer hover:bg-muted/50 transition"
				aria-expanded={open}
			>
				<AlertTriangle className="w-4 h-4 text-yellow-500 flex-shrink-0" />
				<span className="font-medium text-sm whitespace-nowrap flex-shrink-0">
					Needs attention
				</span>
				<span className="text-sm text-muted-foreground truncate min-w-0">
					{parts.join(" · ")}
				</span>
				<span className="ml-auto text-muted-foreground">
					{open ? (
						<ChevronDown className="w-4 h-4" />
					) : (
						<ChevronRight className="w-4 h-4" />
					)}
				</span>
			</button>
			{open && (
				<div className="border-t border-border p-4 space-y-3">
					<Group
						heading="Files that match no episode"
						items={data.unmatchedFiles}
					/>
					<Group
						heading="Matched by title or part"
						items={data.matchedByTitleOrPart.map(
							(episode) =>
								`${episodeLabel(episode)} (${episode.how === "part" ? "in parts" : "by title"})`,
						)}
					/>
				</div>
			)}
		</div>
	);
}
