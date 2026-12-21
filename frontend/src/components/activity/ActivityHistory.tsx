"use client";

import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import {
	CalendarDays,
	CheckCircle2,
	Clock,
	History,
	Layers,
	Loader2,
	PlayCircle,
	User,
	XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import SelectDropdown from "@/components/SelectDropdown";
import BlocklistActions from "@/components/BlocklistActions";
import ImportFailedActions from "@/components/ImportFailedActions";
import TrustBadge from "@/components/TrustBadge";
import { DownloadStatusBadge } from "@/components/StatusBadge";
import { formatBytes } from "@/lib/format";
import type { HistoryStatusGroups } from "@/lib/historyStatuses";
import {
	fetchPlaybackHistory,
	type PlaybackHistoryEntry,
} from "@/lib/playbackActivity";
import { mergeNewestRows, useNewestPagePoll } from "@/hooks/useNewestPagePoll";
import { DOWNLOAD_HISTORY_KEY } from "@/lib/historyStatuses";
import { PlaybackHistoryRow } from "./PlaybackHistoryRow";
import type { DownloadRow } from "./types";

// Rows read per page from each history, and again with every Load older.
export const HISTORY_PAGE_SIZE = 50;

export type HistoryType =
	| "all"
	| "downloads"
	| "completed"
	| "failed"
	| "playback";
export type HistoryRange = "1d" | "7d" | "30d" | "all";

const RANGE_SECONDS: Record<HistoryRange, number | null> = {
	"1d": 24 * 3600,
	"7d": 7 * 24 * 3600,
	"30d": 30 * 24 * 3600,
	all: null,
};

export type HistoryEvent =
	| { kind: "completed" | "failed"; at: number; download: DownloadRow }
	| { kind: "playback"; at: number; entry: PlaybackHistoryEntry };

function eventKey(event: HistoryEvent): string {
	return event.kind === "playback"
		? `playback-${event.entry.id}`
		: `download-${event.download.id}`;
}

// Settled downloads and finished play sessions as one list, newest first.
export function buildEvents(
	downloads: DownloadRow[],
	playback: PlaybackHistoryEntry[],
	groups: HistoryStatusGroups | undefined,
): HistoryEvent[] {
	const events: HistoryEvent[] = [];
	for (const download of downloads) {
		if (groups?.completed.includes(download.status)) {
			events.push({
				kind: "completed",
				at: Date.parse(download.completed_at || download.started_at),
				download,
			});
		} else if (groups?.failed.includes(download.status)) {
			events.push({
				kind: "failed",
				at: Date.parse(download.started_at),
				download,
			});
		}
	}
	for (const entry of playback) {
		const at = Date.parse(entry.startedAt ?? entry.endedAt ?? "");
		events.push({ kind: "playback", at: Number.isNaN(at) ? 0 : at, entry });
	}
	return events.sort((a, b) => b.at - a.at);
}

export function matchesFilters(
	event: HistoryEvent,
	type: HistoryType,
	person: string,
	since: number | null,
): boolean {
	if (since !== null && event.at < since) return false;
	if (type === "downloads" && event.kind === "playback") return false;
	if (type === "completed" && event.kind !== "completed") return false;
	if (type === "failed" && event.kind !== "failed") return false;
	if (type === "playback" && event.kind !== "playback") return false;
	// Downloads belong to nobody in particular, so a chosen person shows only their playback.
	if (person !== "all") {
		return (
			event.kind === "playback" && (event.entry.username ?? "") === person
		);
	}
	return true;
}

// Local midnight of a time, the key events are grouped by.
function dayStart(at: number): number {
	const date = new Date(at);
	date.setHours(0, 0, 0, 0);
	return date.getTime();
}

export function dayLabel(day: number, now: number = Date.now()): string {
	const today = dayStart(now);
	if (day === today) return "Today";
	const yesterday = new Date(today);
	yesterday.setDate(yesterday.getDate() - 1);
	if (day === yesterday.getTime()) return "Yesterday";
	return new Date(day).toLocaleDateString([], {
		weekday: "long",
		month: "long",
		day: "numeric",
		year:
			new Date(day).getFullYear() === new Date(now).getFullYear()
				? undefined
				: "numeric",
	});
}

function timeOfDay(at: number): string {
	return new Date(at).toLocaleTimeString([], {
		hour: "2-digit",
		minute: "2-digit",
	});
}

function DownloadEventRow({
	event,
}: {
	event: Extract<HistoryEvent, { kind: "completed" | "failed" }>;
}) {
	const download = event.download;
	const failed = event.kind === "failed";
	return (
		<div className="flex items-start gap-3 p-4">
			<span
				className={`p-2 rounded-lg shrink-0 ${failed ? "bg-red-500/20 text-red-500" : "bg-green-500/20 text-green-500"}`}
			>
				{failed ? (
					<XCircle className="w-4 h-4" />
				) : (
					<CheckCircle2 className="w-4 h-4" />
				)}
			</span>
			<div className="flex-1 min-w-0">
				<div className="flex flex-wrap justify-between items-start gap-x-3 gap-y-1">
					<h3
						className="font-semibold text-sm max-w-full truncate"
						title={download.torrent_title}
					>
						{download.torrent_title}
					</h3>
					<div className="flex items-center gap-2 shrink-0">
						<DownloadStatusBadge status={download.status} />
						<span
							className="text-xs text-muted-foreground"
							title={new Date(event.at).toLocaleString()}
						>
							{timeOfDay(event.at)}
						</span>
					</div>
				</div>
				{failed && download.error_message && (
					<p className="text-xs text-destructive mt-1">
						{download.error_message}
					</p>
				)}
				<div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground mt-1">
					<span className="px-2 py-0.5 bg-muted rounded">
						{download.indexer}
					</span>
					<TrustBadge
						trustCategory={download.trust_category}
						safetyTemplate={download.safety_template}
					/>
					{download.download_mode === "manual" && (
						<span className="px-2 py-0.5 bg-purple-500/20 text-purple-500 rounded">
							Manual
						</span>
					)}
					{!failed && <span>{download.quality}</span>}
					{!failed && <span>{formatBytes(download.size)}</span>}
					<span>
						{failed ? "Started" : "Completed"}{" "}
						{new Date(event.at).toLocaleString()}
					</span>
				</div>
				{failed && (
					<div className="flex flex-wrap items-center gap-2 mt-2">
						{download.status === "import_failed" && (
							<ImportFailedActions
								historyId={download.id}
								itemUrl={download.item_url}
								releaseTitle={download.torrent_title}
							/>
						)}
						<BlocklistActions
							mediaType={download.media_type}
							mediaId={download.media_id}
							releaseTitle={download.torrent_title}
						/>
					</div>
				)}
			</div>
		</div>
	);
}

const PLAYBACK_HISTORY_KEY = ["playback-history"];

type PlaybackPage = Awaited<ReturnType<typeof fetchPlaybackHistory>>;

async function fetchDownloadHistory(skip: number): Promise<DownloadRow[]> {
	const response = await api.get("/history/", {
		params: { limit: HISTORY_PAGE_SIZE, skip },
	});
	return response.data;
}

// Loaded download pages with the newest rows read again. An older page is read again only
// while one of its downloads is still under way.
async function refreshDownloadPages(
	loaded: DownloadRow[][],
	activeStatuses: string[],
): Promise<DownloadRow[][] | null> {
	const pages = mergeNewestRows(
		loaded,
		await fetchDownloadHistory(0),
		HISTORY_PAGE_SIZE,
	);
	if (!pages) return null;
	const underWay = pages.flatMap((page, index) =>
		index > 0 && page.some((row) => activeStatuses.includes(row.status))
			? [index]
			: [],
	);
	const latest = new Map<number, DownloadRow>();
	await Promise.all(
		underWay.map(async (index) => {
			const rows = await fetchDownloadHistory(index * HISTORY_PAGE_SIZE);
			for (const row of rows) latest.set(row.id, row);
		}),
	);
	return pages.map((page) => page.map((row) => latest.get(row.id) ?? row));
}

// Loaded playback pages with the sessions that ended since put in front.
async function refreshPlaybackPages(
	loaded: PlaybackPage[],
): Promise<PlaybackPage[] | null> {
	const newest = await fetchPlaybackHistory(HISTORY_PAGE_SIZE, 0);
	const pages = mergeNewestRows(
		loaded.map((page) => page.items),
		newest.items,
		HISTORY_PAGE_SIZE,
	);
	return pages?.map((items) => ({ items, total: newest.total })) ?? null;
}

// Completed and failed downloads and finished play sessions, grouped by day, with filters
// for the kind of event, the person and the time range.
export default function ActivityHistory({
	canViewPlayback,
	statusGroups,
	hasDownloadsInProgress,
}: {
	canViewPlayback: boolean;
	statusGroups: HistoryStatusGroups | undefined;
	// Downloads or torrents are under way, so the page is not empty even without history.
	hasDownloadsInProgress: boolean;
}) {
	const [type, setType] = useState<HistoryType>("all");
	const [person, setPerson] = useState("all");
	const [range, setRange] = useState<HistoryRange>("all");

	const downloadsQuery = useInfiniteQuery({
		queryKey: DOWNLOAD_HISTORY_KEY,
		queryFn: ({ pageParam }) => fetchDownloadHistory(pageParam),
		initialPageParam: 0,
		getNextPageParam: (lastPage, pages) =>
			lastPage.length === HISTORY_PAGE_SIZE
				? pages.length * HISTORY_PAGE_SIZE
				: undefined,
	});
	useNewestPagePoll<DownloadRow[]>({
		queryKey: DOWNLOAD_HISTORY_KEY,
		refresh: (loaded) =>
			refreshDownloadPages(loaded, statusGroups?.active ?? []),
		enabled: downloadsQuery.isSuccess,
	});
	const playbackQuery = useInfiniteQuery({
		queryKey: PLAYBACK_HISTORY_KEY,
		queryFn: ({ pageParam }) =>
			fetchPlaybackHistory(HISTORY_PAGE_SIZE, pageParam),
		initialPageParam: 0,
		getNextPageParam: (lastPage, pages) => {
			const loaded = pages.reduce(
				(sum, page) => sum + page.items.length,
				0,
			);
			return loaded < lastPage.total ? loaded : undefined;
		},
		enabled: canViewPlayback,
	});
	useNewestPagePoll<PlaybackPage>({
		queryKey: PLAYBACK_HISTORY_KEY,
		refresh: refreshPlaybackPages,
		enabled: canViewPlayback && playbackQuery.isSuccess,
	});

	const downloads = downloadsQuery.data?.pages.flat() ?? [];
	const playback = canViewPlayback
		? (playbackQuery.data?.pages.flatMap((page) => page.items) ?? [])
		: [];
	const playbackTotal = playbackQuery.data?.pages[0]?.total ?? 0;
	const allEvents = buildEvents(downloads, playback, statusGroups);

	// Only events newer than the oldest row loaded from a history with more pages are shown,
	// so one history never fills a gap the other has not loaded yet.
	const oldestOf = (times: number[]) =>
		times.length ? Math.min(...times) : Infinity;
	const cutoffs: number[] = [];
	if (downloadsQuery.hasNextPage)
		cutoffs.push(
			oldestOf(downloads.map((row) => Date.parse(row.started_at))),
		);
	if (canViewPlayback && playbackQuery.hasNextPage)
		cutoffs.push(
			oldestOf(
				playback.map((entry) => Date.parse(entry.startedAt ?? "")),
			),
		);
	const cutoff = cutoffs.length ? Math.max(...cutoffs) : -Infinity;
	// The time of the newest read stands in for now, so the list only changes when data does.
	const readAt = Math.max(
		downloadsQuery.dataUpdatedAt,
		playbackQuery.dataUpdatedAt,
	);
	const rangeSeconds = RANGE_SECONDS[range];
	const since = rangeSeconds === null ? null : readAt - rangeSeconds * 1000;
	const events = allEvents.filter(
		(event) =>
			event.at >= cutoff && matchesFilters(event, type, person, since),
	);
	const canLoadOlder =
		(downloadsQuery.hasNextPage ||
			(canViewPlayback && playbackQuery.hasNextPage)) &&
		(since === null || cutoff >= since);
	const loadingOlder =
		downloadsQuery.isFetchingNextPage || playbackQuery.isFetchingNextPage;
	const loadOlder = () => {
		if (downloadsQuery.hasNextPage) downloadsQuery.fetchNextPage();
		if (canViewPlayback && playbackQuery.hasNextPage)
			playbackQuery.fetchNextPage();
	};

	const days: { day: number; events: HistoryEvent[] }[] = [];
	for (const event of events) {
		const day = dayStart(event.at);
		const last = days[days.length - 1];
		if (last && last.day === day) last.events.push(event);
		else days.push({ day, events: [event] });
	}

	const people = [
		...new Set(
			playback
				.map((entry) => entry.username)
				.filter((name): name is string => Boolean(name)),
		),
	].sort((a, b) => a.localeCompare(b));

	const typeOptions: {
		value: HistoryType;
		label: string;
		icon: typeof Layers;
	}[] = [
		{ value: "all", label: "All activity", icon: Layers },
		{ value: "downloads", label: "Downloads", icon: History },
		{
			value: "completed",
			label: "Completed downloads",
			icon: CheckCircle2,
		},
		{ value: "failed", label: "Failed downloads", icon: XCircle },
		...(canViewPlayback
			? [
					{
						value: "playback" as const,
						label: "Playback",
						icon: PlayCircle,
					},
				]
			: []),
	];

	const loading =
		downloadsQuery.isLoading ||
		(canViewPlayback && playbackQuery.isLoading);
	const nothingAtAll =
		!loading &&
		!hasDownloadsInProgress &&
		downloads.length === 0 &&
		playback.length === 0;

	return (
		<section>
			<div className="flex flex-wrap items-center justify-between gap-3 mb-4">
				<div>
					<h2 className="text-xl font-bold flex items-center gap-2">
						<History className="w-5 h-5 text-primary" />
						History
					</h2>
					{canViewPlayback && (
						<p className="text-sm text-muted-foreground mt-1">
							Finished Playback ({playbackTotal})
						</p>
					)}
				</div>
				<div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
					<div className="w-full sm:w-52">
						<SelectDropdown
							value={type}
							onChange={setType}
							ariaLabel="Activity shown"
							options={typeOptions}
						/>
					</div>
					{canViewPlayback && (
						<div className="w-full sm:w-44">
							<SelectDropdown
								value={person}
								onChange={setPerson}
								ariaLabel="Person"
								options={[
									{
										value: "all",
										label: "Everyone",
										icon: User,
									},
									...people.map((name) => ({
										value: name,
										label: name,
										icon: User,
									})),
								]}
							/>
						</div>
					)}
					<div className="w-full sm:w-44">
						<SelectDropdown
							value={range}
							onChange={setRange}
							ariaLabel="Time range"
							options={[
								{
									value: "1d",
									label: "Last 24 hours",
									icon: Clock,
								},
								{
									value: "7d",
									label: "Last 7 days",
									icon: CalendarDays,
								},
								{
									value: "30d",
									label: "Last 30 days",
									icon: CalendarDays,
								},
								{
									value: "all",
									label: "All time",
									icon: CalendarDays,
								},
							]}
						/>
					</div>
				</div>
			</div>

			{loading ? (
				<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-6 flex items-center gap-2 text-muted-foreground">
					<Loader2 className="w-5 h-5 animate-spin" />
					Loading activity...
				</div>
			) : nothingAtAll ? (
				<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-12 text-center">
					<h3 className="text-2xl font-bold mb-4">
						No Download Activity
					</h3>
					<p className="text-muted-foreground">
						Downloads will appear here once you start adding media
						to your library
					</p>
				</div>
			) : days.length === 0 ? (
				<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-6 text-muted-foreground">
					No activity matches these filters.
				</div>
			) : (
				<div className="space-y-6">
					{days.map(({ day, events: dayEvents }) => (
						<div key={day}>
							<h3 className="text-sm font-semibold text-muted-foreground mb-2 flex items-center gap-2">
								<CalendarDays className="w-4 h-4" />
								{dayLabel(day, readAt)}
								<span className="font-normal">
									({dayEvents.length})
								</span>
							</h3>
							<div className="bg-card text-card-foreground rounded-lg shadow border border-border divide-y divide-border">
								{dayEvents.map((event) =>
									event.kind === "playback" ? (
										<PlaybackHistoryRow
											key={eventKey(event)}
											entry={event.entry}
										/>
									) : (
										<DownloadEventRow
											key={eventKey(event)}
											event={event}
										/>
									),
								)}
							</div>
						</div>
					))}
				</div>
			)}

			{canLoadOlder && !loading && (
				<div className="flex justify-center mt-4">
					<button
						onClick={loadOlder}
						disabled={loadingOlder}
						className="px-4 py-2 border border-border rounded-lg hover:bg-accent transition flex items-center gap-2 text-sm cursor-pointer disabled:cursor-not-allowed"
					>
						{loadingOlder ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<History className="w-4 h-4" />
						)}
						Load older
					</button>
				</div>
			)}
		</section>
	);
}
