"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
	Search,
	RotateCcw,
	Link2,
	Magnet,
	ChevronDown,
	ChevronUp,
	Copy,
	ExternalLink,
} from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import { useToast } from "@/components/toast/ToastProvider";
import { listSources, reAddSource } from "@/lib/api/downloads";
import type { SourceItem } from "@/types/downloads";
import { pageWidthClass } from "@/lib/pageLayout";
import { parseUtc } from "@/lib/format";
import { withCleanup } from "@/lib/withCleanup";

export default function SourceArchivePage() {
	const { hasPermission } = usePermissions();
	const canManage = hasPermission("system.downloads");
	const [search, setSearch] = useState("");
	const [query, setQuery] = useState("");
	const [busyId, setBusyId] = useState<number | null>(null);
	const toast = useToast();

	const {
		data: sources,
		isLoading,
		refetch,
	} = useQuery({
		queryKey: ["download-sources", query],
		queryFn: () => listSources(query || undefined),
	});

	const handleReAdd = async (source: SourceItem) => {
		setBusyId(source.id);
		const releaseTitle = source.torrent_title ?? undefined;
		await withCleanup(
			async () => {
				try {
					await reAddSource(source.id);
					toast.success("Re-added to download client", {
						description: releaseTitle,
					});
					refetch();
				} catch (err: unknown) {
					toast.error("Couldn't re-add to download client", {
						description: [
							releaseTitle,
							err instanceof Error ? err.message : undefined,
						]
							.filter(Boolean)
							.join(". "),
					});
				}
			},
			() => {
				setBusyId(null);
			},
		);
	};

	return (
		<div className={`${pageWidthClass("wide")} py-8`}>
			<div className="mb-6">
				<h1 className="text-xl font-bold">Source Archive</h1>
				<p className="text-sm text-muted-foreground">
					Every downloaded release&apos;s magnet and .torrent, ready
					to re-add
				</p>
			</div>

			<div>
				{!canManage ? (
					<div className="bg-card rounded-lg shadow p-12 text-center text-muted-foreground">
						You do not have permission to view the source archive.
					</div>
				) : (
					<>
						<form
							onSubmit={(e) => {
								e.preventDefault();
								setQuery(search.trim());
							}}
							className="flex gap-2 mb-6"
						>
							<div className="relative flex-1">
								<Search className="w-4 h-4 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
								<input
									value={search}
									onChange={(e) => setSearch(e.target.value)}
									placeholder="Search by release title..."
									className="w-full pl-10 pr-4 py-2.5 rounded-lg bg-background border border-border text-sm focus:outline-none"
								/>
							</div>
							<button
								type="submit"
								className="px-4 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 text-sm cursor-pointer"
							>
								Search
							</button>
						</form>

						{isLoading ? (
							<div className="text-center py-12 text-muted-foreground">
								Loading...
							</div>
						) : !sources || sources.length === 0 ? (
							<div className="bg-card rounded-lg shadow p-12 text-center">
								<h2 className="text-xl font-bold mb-2">
									No stored sources
								</h2>
								<p className="text-muted-foreground">
									Downloaded releases and their
									magnet/.torrent links appear here.
								</p>
							</div>
						) : (
							<div className="space-y-2">
								{sources.map((s) => (
									<SourceRow
										key={s.id}
										source={s}
										busy={busyId === s.id}
										onReAdd={() => handleReAdd(s)}
									/>
								))}
							</div>
						)}
					</>
				)}
			</div>
		</div>
	);
}

// One stored value in the detail panel, shown in full with a copy button and, for a web
// address, a button that opens it.
function SourceField({
	label,
	value,
	link = false,
}: {
	label: string;
	value: string;
	link?: boolean;
}) {
	const toast = useToast();
	const copy = async () => {
		try {
			await navigator.clipboard.writeText(value);
			toast.success(`${label} copied`);
		} catch {
			toast.error(`Couldn't copy the ${label.toLowerCase()}`);
		}
	};
	return (
		<div>
			<p className="text-xs font-medium text-muted-foreground mb-1">
				{label}
			</p>
			<div className="flex items-start gap-2">
				<code className="flex-1 min-w-0 text-xs bg-muted rounded px-2 py-1.5 break-all select-all">
					{value}
				</code>
				<button
					type="button"
					onClick={copy}
					className="p-1.5 bg-muted rounded hover:bg-muted/80 transition cursor-pointer flex-shrink-0"
					title={`Copy ${label.toLowerCase()}`}
					aria-label={`Copy ${label.toLowerCase()}`}
				>
					<Copy className="w-3.5 h-3.5" />
				</button>
				{link && (
					<a
						href={value}
						target="_blank"
						rel="noopener noreferrer"
						className="p-1.5 bg-muted rounded hover:bg-muted/80 transition cursor-pointer flex-shrink-0"
						title={`Open ${label.toLowerCase()}`}
						aria-label={`Open ${label.toLowerCase()}`}
					>
						<ExternalLink className="w-3.5 h-3.5" />
					</a>
				)}
			</div>
		</div>
	);
}

// A stored release. Clicking the title or details opens everything Kinora kept for it.
function SourceRow({
	source,
	busy,
	onReAdd,
}: {
	source: SourceItem;
	busy: boolean;
	onReAdd: () => void;
}) {
	const [expanded, setExpanded] = useState(false);
	// A click that ends a text selection, such as copying the title, leaves the row as it is.
	const toggle = () => {
		if (window.getSelection()?.toString()) return;
		setExpanded((e) => !e);
	};
	const fields = [
		{ label: "Magnet link", value: source.magnet_link },
		{ label: "Torrent URL", value: source.torrent_url, link: true },
		{ label: "Info hash", value: source.info_hash ?? source.torrent_hash },
		{ label: "Indexer page", value: source.indexer_page_url, link: true },
	].filter(
		(field): field is { label: string; value: string; link?: boolean } =>
			Boolean(field.value),
	);

	return (
		<div className="bg-card text-card-foreground rounded-lg shadow p-4">
			<div className="flex items-center justify-between gap-3">
				<div className="min-w-0 flex-1 cursor-pointer" onClick={toggle}>
					<p className="font-medium text-sm truncate">
						{source.torrent_title}
					</p>
					<div className="flex gap-3 text-xs text-muted-foreground mt-1 flex-wrap items-center">
						{source.media_type && (
							<span className="capitalize px-2 py-0.5 bg-muted rounded">
								{source.media_type}
							</span>
						)}
						{source.indexer && <span>{source.indexer}</span>}
						{source.quality && <span>{source.quality}</span>}
						{source.status && <span>· {source.status}</span>}
						{source.magnet_link && (
							<Magnet
								className="w-3.5 h-3.5"
								aria-label="magnet available"
							/>
						)}
						{source.torrent_url && (
							<Link2
								className="w-3.5 h-3.5"
								aria-label="torrent url available"
							/>
						)}
					</div>
				</div>
				<button
					onClick={onReAdd}
					disabled={busy}
					className="flex items-center gap-1.5 px-3 py-2 rounded-lg border border-border hover:bg-accent text-sm cursor-pointer flex-shrink-0 disabled:opacity-50"
				>
					<RotateCcw className="w-4 h-4" /> Re-add
				</button>
				<button
					onClick={() => setExpanded((e) => !e)}
					className="p-1 rounded hover:bg-accent cursor-pointer flex-shrink-0"
					aria-label={expanded ? "Collapse" : "Expand"}
				>
					{expanded ? (
						<ChevronUp className="w-5 h-5" />
					) : (
						<ChevronDown className="w-5 h-5" />
					)}
				</button>
			</div>
			{expanded && (
				<div className="mt-4 pt-4 border-t border-border space-y-3">
					{fields.map((field) => (
						<SourceField key={field.label} {...field} />
					))}
					<p className="text-xs text-muted-foreground">
						Stored {parseUtc(source.created_at).toLocaleString()}
					</p>
				</div>
			)}
		</div>
	);
}
