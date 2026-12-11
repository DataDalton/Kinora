"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	Award,
	Ban,
	BadgeCheck,
	Captions,
	CircleSlash,
	Clock,
	Database,
	Globe,
	Lightbulb,
	Link2,
	Lock,
	Microscope,
	RefreshCw,
	Share2,
	ShieldAlert,
	ShieldCheck,
	SkipForward,
	Timer,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	MeshFeatureSwitch,
	MeshFeatures,
	MeshIndexerSharing,
	MeshIndexerStatus,
} from "@/types/mesh";
import {
	CardHeader,
	DetailsToggle,
	MESH_QUERY_KEY,
	SwitchTrack,
	cardClass,
	errorDetail,
	switchColumn,
} from "./meshUtils";

const SHARING_KEY = [...MESH_QUERY_KEY, "indexers"];

// One side of a feature and the text its Details show. The switch column it sets comes from
// the backend's switch list, by the row's kind and the side.
interface FeatureSide {
	label: string;
	description: string;
}

interface FeatureRow {
	kind: string;
	icon: LucideIcon;
	summary: string;
	share?: FeatureSide;
	use?: FeatureSide;
}

interface FeatureGroup {
	title: string;
	icon: LucideIcon;
	intro: string;
	rows: FeatureRow[];
}

const FEATURE_GROUPS: FeatureGroup[] = [
	{
		title: "Safety reports",
		icon: ShieldCheck,
		intro: "Members warn each other about torrents and sites, by hash and site name only.",
		rows: [
			{
				kind: "malware",
				icon: ShieldAlert,
				summary:
					"Warns members about torrents that hold executables, scripts or disguised files.",
				share: {
					label: "Share malware reports",
					description:
						"Sent when validation finds such files in a torrent. Only the hash and the reason go out.",
				},
				use: {
					label: "Use malware reports",
					description:
						"Kinora checks each reported file list itself, and automatic downloads skip a torrent only once that check agrees. Search shows a warning with the check's state.",
				},
			},
			{
				kind: "dead",
				icon: CircleSlash,
				summary:
					"Tells members which downloads stalled with no seeders left.",
				share: {
					label: "Share dead torrents",
					description:
						"Sent once the public trackers, asked through the VPN, list no seeders for a stalled download.",
				},
				use: {
					label: "Use dead torrent reports",
					description:
						"Search ranks reported torrents last until seeders return, and never hides them.",
				},
			},
			{
				kind: "indexer.status",
				icon: Globe,
				summary:
					"Tells members when a built-in indexer goes down or is blocked.",
				share: {
					label: "Share indexer status",
					description:
						"Sent when a built-in indexer goes down, gets blocked by Cloudflare, or comes back. Custom indexers are never reported.",
				},
				use: {
					label: "Show indexer status",
					description:
						"Shows the reports next to each indexer below. Searching stays the same.",
				},
			},
		],
	},
	{
		title: "Release facts",
		icon: Database,
		intro: "Members fill each other's release index, so a search finds what any member indexed.",
		rows: [
			{
				kind: "release.bundle",
				icon: Share2,
				summary:
					"Fills members' release indexes, so a search finds more releases.",
				share: {
					label: "Share release facts",
					description:
						"Sends the hash, title, size, site name, seeders and leechers of releases from sources that allow sharing. The whole index goes out slowly after joining, and new releases follow soon after indexing. Links, uploader names and private sources are never sent.",
				},
				use: {
					label: "Use release facts",
					description:
						"Searches also find releases known only from members, labeled with the member and site. They count as the lowest trust tier until Kinora indexes them itself.",
				},
			},
			{
				kind: "release.seeders",
				icon: RefreshCw,
				summary:
					"Counts seeders of shared releases, split between members.",
				share: {
					label: "Take part in the seeder refresh",
					description:
						"Asks the public trackers through the VPN, so each release is checked about once a day. Counts from members are used with Use release facts.",
				},
			},
		],
	},
	{
		title: "Download outcomes",
		icon: BadgeCheck,
		intro: "Members pick releases that worked for others. These only break ties between equally scored releases.",
		rows: [
			{
				kind: "release.confirm",
				icon: BadgeCheck,
				summary:
					"Tells members whether each download turned out to be the right title.",
				share: {
					label: "Share confirmations",
					description:
						"Sends whether a download imported, failed validation, or held another title. Only the hash, the TMDB, AniList or Deezer id and the outcome go out.",
				},
				use: {
					label: "Use confirmations",
					description:
						"Prefers the release several members imported for the title. Manual search shows the counts and warns about wrong content.",
				},
			},
			{
				kind: "release.speed",
				icon: Timer,
				summary: "Shares how fast each finished download went.",
				share: {
					label: "Share download speed",
					description:
						"Sends the average speed and time of each finished download, by hash only.",
				},
				use: {
					label: "Use download speed",
					description:
						"Prefers the release that downloaded faster for members. Manual search shows the speed.",
				},
			},
		],
	},
	{
		title: "Release insight",
		icon: Microscope,
		intro: "Members share what imported releases really hold and how they were matched. Nothing counts until two members agree, and none of it starts a download.",
		rows: [
			{
				kind: "release.truth",
				icon: Microscope,
				summary:
					"Tells members what imported files really hold, read from the files.",
				share: {
					label: "Share release truth",
					description:
						"Sends, by hash, what imported files really hold, such as resolution, codec, HDR, bit depth, audio and subtitle languages and runtime. Members learn what this instance downloaded.",
				},
				use: {
					label: "Use release truth",
					description:
						"Once two members agree, a release is scored by its real values, with a warning in manual search when the title claims more. Profile filters still read the title.",
				},
			},
			{
				kind: "title.match",
				icon: Link2,
				summary:
					"Shares which title an unusual release name was matched to by hand.",
				share: {
					label: "Share title matches",
					description:
						"Sent after a manual match in the import queue or an interactive search download. Only the hash, a digest of the name and the TMDB or AniList id go out.",
				},
				use: {
					label: "Use title matches",
					description:
						"Two members agreeing help match a name Kinora could not match. A name Kinora matched itself stays as it is.",
				},
			},
			{
				kind: "subtitle.fact",
				icon: Captions,
				summary: "Shares which subtitle went with a release.",
				share: {
					label: "Share subtitle facts",
					description:
						"Sends the provider and id, or the digest of a bundled subtitle file, with its language and how it was matched. Never the subtitle itself.",
				},
				use: {
					label: "Use subtitle facts",
					description:
						"Shows the subtitles members matched to a release in manual search.",
				},
			},
			{
				kind: "media.markers",
				icon: SkipForward,
				summary:
					"Shares where intros, recaps and credits are in each video of a release.",
				share: {
					label: "Share skip markers",
					description:
						"Sent after media analysis, by hash and file size, with the start and end of each part. Only markers good enough for a skip button go out.",
				},
				use: {
					label: "Use skip markers",
					description:
						"Fills skip buttons for the same release before local analysis finds them, a little less trusted. Local analysis replaces them once it finds a part.",
				},
			},
			{
				kind: "subtitle.offset",
				icon: Clock,
				summary: "Shares the subtitle delay a release needed.",
				share: {
					label: "Share subtitle delays",
					description:
						"Sent when a profile sets a delay, by hash, file size and track. Subtitle files are named by a digest, never by name, and nothing says who watched.",
				},
				use: {
					label: "Use subtitle delays",
					description:
						"The player suggests the delay members set for the same track. It changes only when the viewer accepts.",
				},
			},
			{
				kind: "reputation",
				icon: Award,
				summary:
					"Rates uploaders and release groups from what members reported.",
				use: {
					label: "Use uploader reputation",
					description:
						"Shows ratings for uploaders on the built-in public sites in manual search and Suggestions. It only suggests Trusted uploaders and never adds one.",
				},
			},
			{
				kind: "hints",
				icon: Lightbulb,
				summary:
					"Shows when members have a better release than a file in the library.",
				use: {
					label: "Use better-release hints",
					description:
						"Shown in Suggestions and on each title. Nothing downloads because of a hint, and the profile's upgrade rules stay in charge.",
				},
			},
		],
	},
];

function memberCount(count: number): string {
	return count === 1
		? "1 mesh member reports"
		: `${count} mesh members report`;
}

// The notice for what other members report about a site, or null when none report a problem.
function meshStatusNotice(status?: MeshIndexerStatus | null): string | null {
	if (!status) return null;
	const parts: string[] = [];
	if (status.down > 0)
		parts.push(`${memberCount(status.down)} this site down`);
	if (status.blocked > 0)
		parts.push(
			`${memberCount(status.blocked)} it blocked by Cloudflare or a similar check`,
		);
	if (status.global_down)
		parts.push(`${status.global_down} global mesh nodes report it down`);
	if (status.global_blocked)
		parts.push(
			`${status.global_blocked} global mesh nodes report it blocked`,
		);
	return parts.length ? parts.join(", and ") : null;
}

// One Share or Use cell, a switch when the feature has that side and a muted no-side icon when it does not.
function SideCell({
	side,
	column,
	checked,
	disabled,
	onToggle,
}: {
	side?: FeatureSide;
	column: "Share" | "Use";
	checked: boolean;
	disabled: boolean;
	onToggle: () => void;
}) {
	return (
		<div className="w-16 flex flex-col items-center gap-1 flex-shrink-0">
			<span className="md:hidden text-xs text-muted-foreground">
				{column}
			</span>
			{side ? (
				<button
					type="button"
					role="switch"
					aria-checked={checked}
					aria-label={side.label}
					title={side.label}
					disabled={disabled}
					onClick={onToggle}
					className="cursor-pointer disabled:opacity-50"
				>
					<SwitchTrack checked={checked} />
				</button>
			) : (
				<span
					className="h-6 flex items-center text-muted-foreground/50"
					title={`This feature has no ${column.toLowerCase()} side`}
					aria-label={`This feature has no ${column.toLowerCase()} side`}
				>
					<Ban className="w-4 h-4" />
				</span>
			)}
		</div>
	);
}

// The column titles above the rows, shown on wide screens where the cells carry no labels.
function ColumnTitles({ first }: { first: string }) {
	return (
		<div className="hidden md:flex items-center gap-4 px-3 text-xs uppercase tracking-wide text-muted-foreground">
			<span className="flex-1">{first}</span>
			<span className="w-16 text-center">Share</span>
			<span className="w-16 text-center">Use</span>
		</div>
	);
}

// One table of every share and use switch, one row per feature, followed by which indexers'
// releases may be shared.
export default function MeshSharingCard({
	features,
	switches,
}: {
	features: MeshFeatures;
	switches: MeshFeatureSwitch[];
}) {
	const queryClient = useQueryClient();
	const toast = useToast();

	const featureMutation = useMutation({
		mutationFn: async (body: MeshFeatures) => {
			await api.put("/mesh/features", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't change sharing", {
				description: errorDetail(error),
			});
		},
	});

	const { data: indexers, isLoading } = useQuery({
		queryKey: SHARING_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/indexers");
			return response.data as MeshIndexerSharing[];
		},
	});

	const shareMutation = useMutation({
		mutationFn: async (entry: { indexer: string; share: boolean }) => {
			await api.put(
				`/mesh/indexers/${encodeURIComponent(entry.indexer)}`,
				{ share: entry.share },
			);
			return entry;
		},
		onSuccess: (entry) => {
			queryClient.invalidateQueries({ queryKey: SHARING_KEY });
			toast.success(
				entry.share
					? `Sharing ${entry.indexer} releases`
					: `Stopped sharing ${entry.indexer} releases`,
			);
		},
		onError: (error: any) => {
			toast.error("Couldn't change sharing", {
				description: errorDetail(error),
			});
		},
	});

	const toggle = (column: string | null) => {
		if (!column) return;
		featureMutation.mutate({
			...features,
			[column]: !features[column],
		});
	};
	const labelOf = (kind: string) =>
		switches.find((entry) => entry.kind === kind)?.label ?? kind;

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Share2}
				title="Sharing"
				intro="Share sends this instance's facts to members. Use lets facts from members change what Kinora shows or picks. Any member may send false facts, so Kinora checks what it can and treats the rest as hints."
			/>

			{FEATURE_GROUPS.map((group) => {
				const GroupIcon = group.icon;
				return (
					<div key={group.title} className="space-y-2">
						<div>
							<div className="flex items-center gap-2 text-sm font-medium">
								<GroupIcon className="w-4 h-4 text-muted-foreground" />
								{group.title}
							</div>
							<p className="text-xs text-muted-foreground mt-0.5">
								{group.intro}
							</p>
						</div>
						<ColumnTitles first="Feature" />
						{group.rows.map((row) => {
							const RowIcon = row.icon;
							const shareColumn = row.share
								? switchColumn(switches, row.kind, "share")
								: null;
							const useColumn = row.use
								? switchColumn(switches, row.kind, "use")
								: null;
							return (
								<div
									key={row.kind}
									className="p-3 bg-muted/50 rounded-lg space-y-2"
								>
									<div className="flex items-center gap-4">
										<div className="flex-1 min-w-0">
											<div className="flex items-center gap-2 text-sm font-medium">
												<RowIcon className="w-4 h-4 text-muted-foreground" />
												{labelOf(row.kind)}
											</div>
											<div className="text-xs text-muted-foreground mt-0.5">
												{row.summary}
											</div>
										</div>
										<SideCell
											side={
												shareColumn
													? row.share
													: undefined
											}
											column="Share"
											checked={
												shareColumn
													? features[shareColumn]
													: false
											}
											disabled={featureMutation.isPending}
											onToggle={() => toggle(shareColumn)}
										/>
										<SideCell
											side={
												useColumn ? row.use : undefined
											}
											column="Use"
											checked={
												useColumn
													? features[useColumn]
													: false
											}
											disabled={featureMutation.isPending}
											onToggle={() => toggle(useColumn)}
										/>
									</div>
									<DetailsToggle>
										{[row.share, row.use]
											.filter(
												(side): side is FeatureSide =>
													!!side,
											)
											.map((side) => (
												<div key={side.label}>
													<div className="font-medium text-foreground">
														{side.label}
													</div>
													<div>
														{side.description}
													</div>
												</div>
											))}
									</DetailsToggle>
								</div>
							);
						})}
					</div>
				);
			})}

			<div className="space-y-2">
				<div>
					<div className="flex items-center gap-2 text-sm font-medium">
						<Globe className="w-4 h-4 text-muted-foreground" />
						Indexers
					</div>
					<p className="text-xs text-muted-foreground mt-0.5">
						Which indexers&apos; releases Share release facts may
						send. Torrents with the private flag are never sent.
					</p>
				</div>
				<ColumnTitles first="Indexer" />
				{isLoading ? (
					<div className="text-sm text-muted-foreground">
						Loading indexers...
					</div>
				) : (
					(indexers ?? []).map((entry) => {
						const notice = meshStatusNotice(entry.mesh_status);
						return (
							<div
								key={entry.indexer}
								className={`flex items-center gap-4 p-3 bg-muted/50 rounded-lg ${
									entry.locked ? "opacity-50" : ""
								}`}
							>
								<div className="flex-1 min-w-0">
									<div className="text-sm font-medium">
										{entry.indexer}
									</div>
									{entry.locked ? (
										<div className="flex items-center gap-1 text-xs text-muted-foreground mt-0.5">
											<Lock className="w-3 h-3" />
											Private tracker, never shared
										</div>
									) : (
										<div className="text-xs text-muted-foreground mt-0.5">
											{entry.kind === "custom"
												? "Custom indexer"
												: "Built in"}
											{entry.share
												? ", shared"
												: ", not shared"}
										</div>
									)}
									{!entry.locked && notice && (
										<div className="flex items-center gap-1 text-xs text-yellow-500 mt-0.5">
											<AlertTriangle className="w-3 h-3" />
											{notice}
										</div>
									)}
								</div>
								{entry.locked ? (
									<div className="w-16 flex flex-col items-center gap-1 flex-shrink-0">
										<span className="md:hidden text-xs text-muted-foreground">
											Share
										</span>
										<SwitchTrack checked={false} disabled />
									</div>
								) : (
									<SideCell
										side={{
											label: `Share ${entry.indexer} releases`,
											description: "",
										}}
										column="Share"
										checked={entry.share}
										disabled={shareMutation.isPending}
										onToggle={() =>
											shareMutation.mutate({
												indexer: entry.indexer,
												share: !entry.share,
											})
										}
									/>
								)}
								<SideCell
									column="Use"
									checked={false}
									disabled
									onToggle={() => undefined}
								/>
							</div>
						);
					})
				)}
			</div>
		</div>
	);
}
