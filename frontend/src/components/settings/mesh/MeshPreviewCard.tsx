"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import SelectDropdown from "@/components/SelectDropdown";
import { Eye } from "lucide-react";
import { api } from "@/lib/api";
import {
	MeshDownloadsPreview,
	MeshInsightPreview,
	MeshPreview,
	MeshPreviewEntry,
	MeshReleaseFactsPreview,
	MeshSummary,
	MeshWorkPreview,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_SLOW_REFRESH_MS,
	StatusBadge,
	cardClass,
} from "./meshUtils";

// A sample entry as a hash prefix and a site name, separated by a middle dot.
function EntryChip({ entry }: { entry: MeshPreviewEntry }) {
	const parts = [entry.hash, entry.site].filter(Boolean);
	return (
		<span className="px-2 py-0.5 rounded bg-muted font-mono text-xs">
			{parts.length ? parts.join(" · ") : entry.kind}
		</span>
	);
}

// Shared or Not shared for one record kind.
function SharePill({ shared }: { shared: boolean }) {
	return (
		<StatusBadge
			status={shared ? "active" : "off"}
			label={shared ? "Shared" : "Not shared"}
		/>
	);
}

// The have list, confirmations and speed facts, each with its current and kept back records.
function DownloadsPreview({ downloads }: { downloads: MeshDownloadsPreview }) {
	const rows = [
		{
			label: "Have list",
			shared: downloads.have.share,
			counts: [
				`${downloads.have.records} part(s) with ${downloads.have.entries} torrent(s)`,
				`${downloads.have.kept} kept private`,
				downloads.have.address
					? "qBittorrent address shared"
					: "qBittorrent address not shared",
				`${downloads.have.received_entries} torrent(s) from ${downloads.have.received_members} member(s)`,
			],
		},
		{
			label: "Release confirmations",
			shared: downloads.confirmations.share,
			counts: [
				`${downloads.confirmations.records} would be shared`,
				`${downloads.confirmations.kept} kept private`,
				`${downloads.confirmations.sent} sent so far`,
				`${downloads.confirmations.received} received`,
			],
		},
		{
			label: "Download speed facts",
			shared: downloads.speeds.share,
			counts: [
				`${downloads.speeds.records} would be shared`,
				`${downloads.speeds.kept} kept private`,
				`${downloads.speeds.sent} sent so far`,
				`${downloads.speeds.received} received`,
			],
		},
	];
	return (
		<>
			{rows.map((row) => (
				<div
					key={row.label}
					className="p-3 bg-muted/50 rounded-lg space-y-2"
				>
					<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
						<div className="flex items-center gap-2">
							<span className="font-medium">{row.label}</span>
							<SharePill shared={row.shared} />
						</div>
						<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
							{row.counts.map((count) => (
								<span key={count}>{count}</span>
							))}
						</div>
					</div>
				</div>
			))}
		</>
	);
}

// Release truth, title matches, subtitle facts, skip markers and subtitle delays, each with its
// current and kept back records.
function InsightPreview({ insight }: { insight: MeshInsightPreview }) {
	const rows = [
		{ label: "Release truth", entry: insight.truth },
		{ label: "Title matches", entry: insight.title_matches },
		{ label: "Subtitle facts", entry: insight.subtitles },
		...(insight.markers
			? [{ label: "Skip markers", entry: insight.markers }]
			: []),
		...(insight.subtitle_offsets
			? [{ label: "Subtitle delays", entry: insight.subtitle_offsets }]
			: []),
	];
	return (
		<>
			{rows.map((row) => (
				<div
					key={row.label}
					className="p-3 bg-muted/50 rounded-lg space-y-2"
				>
					<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
						<div className="flex items-center gap-2">
							<span className="font-medium">{row.label}</span>
							<SharePill shared={row.entry.share} />
						</div>
						<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
							<span>{row.entry.records} would be shared</span>
							<span>{row.entry.kept} kept private</span>
							<span>{row.entry.sent} sent so far</span>
							<span>{row.entry.received} received</span>
						</div>
					</div>
					{row.entry.sample.length > 0 && (
						<div className="flex flex-wrap gap-2">
							{row.entry.sample.map((sample, index) => (
								<EntryChip key={index} entry={sample} />
							))}
						</div>
					)}
				</div>
			))}
		</>
	);
}

// Release fact and seeder refresh bundles, counted in bundles and the releases they hold.
function ReleaseFactsPreview({ facts }: { facts: MeshReleaseFactsPreview }) {
	return (
		<div className="p-3 bg-muted/50 rounded-lg space-y-2">
			<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
				<div className="flex items-center gap-2">
					<span className="font-medium">Release facts</span>
					<SharePill shared={facts.share} />
				</div>
				<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
					<span>
						{facts.bundles} bundle(s) with {facts.entries}{" "}
						release(s)
					</span>
					<span>{facts.kept_bundles} bundle(s) kept private</span>
					<span>
						{facts.pending} release(s) waiting, about{" "}
						{facts.pending_bundles} bundle(s)
					</span>
					<span>{facts.received} received from members</span>
					<span>{facts.sent} sent so far</span>
				</div>
			</div>
			{facts.sample.length > 0 && (
				<div className="flex flex-wrap gap-2">
					{facts.sample.map((sample, index) => (
						<EntryChip key={index} entry={sample} />
					))}
				</div>
			)}
			<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
				<div className="flex items-center gap-2">
					<span className="font-medium">Seeder refresh</span>
					<SharePill shared={facts.seeders.share} />
				</div>
				<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
					<span>
						{facts.seeders.bundles} bundle(s) with{" "}
						{facts.seeders.entries} count(s)
					</span>
					<span>{facts.seeders.sent} sent so far</span>
				</div>
			</div>
		</div>
	);
}

// The shared work splits and the search cache, with what this instance takes part with and its records.
function WorkPreview({ work }: { work: MeshWorkPreview }) {
	return (
		<div className="p-3 bg-muted/50 rounded-lg space-y-2">
			<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
				<div className="flex items-center gap-2">
					<span className="font-medium">
						Proactive indexing split
					</span>
					<SharePill shared={work.proactive.share} />
				</div>
				<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
					<span>{work.proactive.titles} title(s) in the list</span>
					<span>
						{work.proactive.members} other member(s) taking part
					</span>
					<span>{work.proactive.sent} choice record(s) sent</span>
				</div>
			</div>
			<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
				<div className="flex items-center gap-2">
					<span className="font-medium">RSS polling split</span>
					<SharePill shared={work.rss.share} />
				</div>
				<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
					<span>
						{work.rss.feeds.length
							? work.rss.feeds.join(", ")
							: "No feeds"}
					</span>
					<span>{work.rss.members} other member(s) taking part</span>
					<span>{work.rss.records} run report(s) current</span>
					<span>{work.rss.kept} kept private</span>
				</div>
			</div>
			<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
				<div className="flex items-center gap-2">
					<span className="font-medium">Search cache</span>
					<SharePill shared={work.search.share} />
				</div>
				<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
					<span>
						{work.search.records} record(s) with{" "}
						{work.search.entries} search(es)
					</span>
					<span>{work.search.kept} record(s) kept private</span>
					<span>{work.search.pending} search(es) waiting</span>
					<span>{work.search.received} received from members</span>
					<span>{work.search.sent} sent so far</span>
				</div>
			</div>
			{work.search.sample.length > 0 && (
				<div className="flex flex-wrap gap-2">
					{work.search.sample.map((sample, index) => (
						<EntryChip key={index} entry={sample} />
					))}
				</div>
			)}
		</div>
	);
}

// What this instance would share with its meshes, per record kind, whether or not the mesh runs.
export default function MeshPreviewCard({ meshes }: { meshes: MeshSummary[] }) {
	const [meshId, setMeshId] = useState<number | null>(null);

	const { data: preview, isLoading } = useQuery({
		queryKey: [...MESH_QUERY_KEY, "preview", meshId],
		queryFn: async () => {
			const response = await api.get("/mesh/preview", {
				params: meshId === null ? {} : { mesh_id: meshId },
			});
			return response.data as MeshPreview;
		},
		refetchInterval: MESH_SLOW_REFRESH_MS,
		refetchOnWindowFocus: true,
	});

	return (
		<div className={cardClass}>
			<div className="flex flex-wrap items-start justify-between gap-4">
				<CardHeader
					icon={Eye}
					title="What would be shared"
					intro="What this instance would send now, by the rules the mesh node checks before sending. Samples show only the start of a hash or digest and a site name."
				/>
				<SelectDropdown<number>
					value={meshId ?? 0}
					ariaLabel="Preview for"
					options={[
						{ value: 0, label: "All meshes" },
						...meshes.map((mesh) => ({
							value: mesh.id,
							label: mesh.name,
						})),
					]}
					onChange={(value) => setMeshId(value === 0 ? null : value)}
					className="w-48 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
				/>
			</div>

			{isLoading || !preview ? (
				<div className="text-sm text-muted-foreground">
					Loading the preview...
				</div>
			) : (
				<div className="space-y-2">
					{!preview.enabled && (
						<p className="text-xs text-muted-foreground">
							The mesh is not running, so nothing is sent yet.
							This is what would go out once it runs.
						</p>
					)}
					{preview.kinds.map((entry) => (
						<div
							key={entry.kind}
							className="p-3 bg-muted/50 rounded-lg space-y-2"
						>
							<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
								<div className="flex items-center gap-2">
									<span className="font-medium">
										{entry.label}
									</span>
									<SharePill shared={entry.share} />
								</div>
								<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
									<span>
										{entry.would_share} would be shared
									</span>
									<span>
										{entry.kept_private} kept private
									</span>
									<span>{entry.sent} sent so far</span>
								</div>
							</div>
							{entry.sample.length > 0 && (
								<div className="flex flex-wrap gap-2">
									{entry.sample.map((sample, index) => (
										<EntryChip key={index} entry={sample} />
									))}
								</div>
							)}
						</div>
					))}
					{preview.release_facts && (
						<ReleaseFactsPreview facts={preview.release_facts} />
					)}
					{preview.work && <WorkPreview work={preview.work} />}
					{preview.downloads && (
						<DownloadsPreview downloads={preview.downloads} />
					)}
					{preview.insight && (
						<InsightPreview insight={preview.insight} />
					)}
					<div className="p-3 bg-muted/50 rounded-lg space-y-2">
						<div className="flex flex-wrap items-center justify-between gap-2 text-sm">
							<span className="font-medium">
								Releases a report may name
							</span>
							<span className="text-xs text-muted-foreground">
								{preview.releases.count} release(s)
							</span>
						</div>
						{preview.releases.by_site.length > 0 && (
							<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
								{preview.releases.by_site.map((site) => (
									<span key={site.site}>
										{site.site} {site.count}
									</span>
								))}
							</div>
						)}
						{preview.releases.sample.length > 0 && (
							<div className="flex flex-wrap gap-2">
								{preview.releases.sample.map(
									(sample, index) => (
										<EntryChip key={index} entry={sample} />
									),
								)}
							</div>
						)}
					</div>
				</div>
			)}
		</div>
	);
}
