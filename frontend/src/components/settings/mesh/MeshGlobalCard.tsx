"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Activity,
	AlertTriangle,
	ArrowLeftRight,
	EyeOff,
	Gauge,
	Globe,
	HardDrive,
	HardDriveUpload,
	Layers,
	Link2,
	Radio,
	Search,
	ShieldCheck,
	Shuffle,
	Users,
	Wrench,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	MeshGlobalFeatures,
	MeshGlobalState,
	MeshGlobalStatus,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_STATUS_REFRESH_MS,
	MeshStatus,
	SpacePreset,
	SpacePresetPicker,
	StatusBadge,
	MeshPortProblem,
	SwitchRow,
	cardClass,
	errorDetail,
} from "./meshUtils";
import { formatBytes, formatDuration, relativeTime } from "@/lib/format";
import MeshServeLimits from "./MeshServeLimits";

export const GLOBAL_QUERY_KEY = [...MESH_QUERY_KEY, "global"];

// Disk space for other nodes' entries, in MB, inside the bounds the backend sends.
const STORE_PRESETS: SpacePreset[] = [
	{ label: "Small", value: 64, summary: "Enough to take part." },
	{ label: "Medium", value: 256, summary: "Holds more for the mesh." },
	{ label: "Large", value: 1024, summary: "Helps the mesh the most." },
];

function entries(count: number): string {
	return `${count} ${count === 1 ? "entry" : "entries"}`;
}

// The share of the keyspace this node answers for, as a sentence, or nothing before the node reports it.
function heldShareText(share: number | undefined): string {
	if (share === undefined) return "";
	const percent = share * 100;
	const shown =
		percent > 0 && percent < 0.1 ? "under 0.1" : percent.toFixed(1);
	return ` This node answers for about ${shown}% of the index.`;
}

// One figure with its name and a plain line on what it means.
function StatusTile({
	icon: Icon,
	label,
	value,
	detail,
}: {
	icon: LucideIcon;
	label: string;
	value: string;
	detail: string;
}) {
	return (
		<div className="p-3 bg-muted/50 rounded-lg space-y-1">
			<div className="flex items-center gap-2 text-xs text-muted-foreground">
				<Icon className="w-3 h-3" />
				{label}
			</div>
			<div className="text-sm font-medium">{value}</div>
			<div className="text-xs text-muted-foreground">{detail}</div>
		</div>
	);
}

// The chance a node holding an entry is gone before the next refresh, in words.
function churnText(status: MeshGlobalStatus): string {
	const share = `${(status.churn_p * 100).toFixed(1)}%`;
	if (!status.k_measured)
		return `${share}, from only ${status.departures} departure(s) so far`;
	return `${share}, from ${status.departures} departure(s)`;
}

// The global mesh's state in one word and one line.
function globalHealth(
	state: MeshGlobalState,
	meshEnabled: boolean,
): { status: MeshStatus; label: string; text: string } {
	const status = state.status;
	if (!state.enabled)
		return {
			status: "off",
			label: "Off",
			text: "This instance is not in the global mesh.",
		};
	if (!meshEnabled)
		return {
			status: "paused",
			label: "Paused",
			text: "The mesh is paused, so this instance is not connected.",
		};
	if (!status)
		return {
			status: "waiting",
			label: "Connecting",
			text: "Waiting for the mesh node to report.",
		};
	if (status.connected === 0)
		return {
			status: "waiting",
			label: "Searching",
			text: "Looking for other nodes through public trackers.",
		};
	return {
		status: "active",
		label: "Connected",
		text: `Connected to ${status.connected} node(s).`,
	};
}

// What each feature did with the global mesh, from this instance's tables and the node's last report.
function FeatureTiles({
	features,
	status,
	modes,
}: {
	features: MeshGlobalFeatures;
	status: MeshGlobalStatus | null;
	modes: MeshGlobalState["modes"];
}) {
	const serving = status?.serving;
	return (
		<div className="space-y-2">
			<div className="flex items-center gap-2 text-sm font-medium">
				<Activity className="w-4 h-4 text-muted-foreground" />
				Lately
			</div>
			<div className="grid grid-cols-1 md:grid-cols-3 gap-4">
				<StatusTile
					icon={HardDriveUpload}
					label="Torrents offered to strangers"
					value={
						modes.serve_mode === "invite_global"
							? `${features.announced} of ${features.provided} offered`
							: "Off"
					}
					detail={
						modes.serve_mode === "invite_global"
							? `${features.serving} stranger(s) downloading, ${serving?.waiting ?? 0} waiting. ${features.limited} torrent(s) held at the upload limit, ${status?.provides_refused ?? 0} kept private at the last check.`
							: "Strangers do not download from this instance. Turn it on in Downloads."
					}
				/>
				<StatusTile
					icon={Users}
					label="Peers found for downloads"
					value={
						modes.peers_mode === "invite_global"
							? `${features.peer_lookups} lookup(s) today`
							: "Off"
					}
					detail={
						modes.peers_mode === "invite_global"
							? `${features.peers_added} stranger(s) added as peers and ${features.peers_sending} sent data. ${status?.asks_admitted ?? 0} of ${status?.asks_sent ?? 0} ask(s) agreed, ${status?.asks_busy ?? 0} busy. Each lookup uses a one-time key.`
							: "Downloads use members only. Turn it on in Downloads."
					}
				/>
				<StatusTile
					icon={ShieldCheck}
					label="Spot checks"
					value={`${features.checks_passed} passed, ${features.checks_failed} failed`}
					detail={`Kinora tests what strangers claim. ${features.keys_distrusted} node(s) failed and are no longer believed, and ${status?.distrusted_keys ?? 0} count for less.`}
				/>
				<StatusTile
					icon={Search}
					label="Search cache"
					value={`${features.cache_hits} search(es) saved this month`}
					detail={`${features.search_facts} fact(s) from other nodes kept. ${features.searches_shared} search(es) and ${features.release_records_shared} release record(s) shared, as digests only.`}
				/>
				<StatusTile
					icon={AlertTriangle}
					label="Warnings"
					value={`${features.malware_reports} malware, ${features.dead_reports} dead`}
					detail={`${features.record_lookups} lookup(s) today. A malware warning only counts once Kinora's own check of the file list agrees.`}
				/>
				<StatusTile
					icon={Radio}
					label="Site status"
					value={`${features.status_keys} node(s) reporting on built-in sites`}
					detail={`${status?.status_received ?? 0} report(s) heard, ${status?.status_dropped ?? 0} ignored, ${status?.status_sent ?? 0} sent. Uploader ratings answered from memory ${status?.reputation_hits ?? 0} time(s), looked up ${status?.reputation_misses ?? 0} time(s).`}
				/>
			</div>
		</div>
	);
}

// The global mesh tab, as cards for the switch, what is shared and used, what this instance
// gives, its status and the technical figures behind it.
export default function MeshGlobalCard({
	meshEnabled,
	portProblem,
	onNeedPort,
}: {
	meshEnabled: boolean;
	portProblem: MeshPortProblem | null;
	onNeedPort: () => void;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();

	const { data: state } = useQuery({
		queryKey: GLOBAL_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/global");
			return response.data as MeshGlobalState;
		},
		refetchInterval: MESH_STATUS_REFRESH_MS,
	});

	const saveMutation = useMutation({
		mutationFn: async (body: {
			enabled: boolean;
			store_cap_mb: number;
		}) => {
			await api.put("/mesh/global", body);
			return body;
		},
		onSuccess: (body) => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			if (state && body.enabled !== state.enabled)
				toast.success(
					body.enabled
						? "Joined the global mesh"
						: "Left the global mesh",
				);
		},
		onError: (error: any) => {
			toast.error("Couldn't change the global mesh", {
				description: errorDetail(error),
			});
		},
	});

	if (!state) return null;
	const status = state.status;
	const health = globalHealth(state, meshEnabled);

	return (
		<>
			<div className={cardClass}>
				<CardHeader
					icon={Globe}
					title="Global mesh"
					status={health.status}
					statusTitle={health.text}
				/>
				<SwitchRow
					checked={state.enabled}
					disabled={saveMutation.isPending}
					onToggle={() => {
						// Other nodes connect to the mesh port, so joining waits until it works.
						if (!state.enabled && portProblem) {
							toast.error(portProblem.title, {
								description: portProblem.text,
							});
							onNeedPort();
							return;
						}
						saveMutation.mutate({
							enabled: !state.enabled,
							store_cap_mb: state.store_cap_mb,
						});
					}}
					label="Join the global mesh"
					labelClassName="font-semibold"
					summary="Connects to other Kinora users without an invite, to find more releases and peers."
				/>
				<div className="flex items-start gap-3 p-3 rounded-lg text-sm bg-yellow-500/10 border border-yellow-500/50">
					<AlertTriangle className="w-4 h-4 text-yellow-500 flex-shrink-0 mt-0.5" />
					<div className="space-y-1">
						<div className="font-medium">
							Strangers can be malicious
						</div>
						<div className="text-xs text-muted-foreground">
							Anyone can join, and a node may send false facts or
							try to learn what this instance downloads. Kinora
							gives new nodes little weight, limits each one and
							checks what it can, so treat what strangers send as
							hints.
						</div>
						<div className="text-xs text-muted-foreground">
							{
								"The one-time keys that lookups use share this instance's IP address, so a stranger who sees both can link them. Reports this instance shares are signed with a key that changes every week. Each new key starts with no trust and counts fully after a week, so new reports count for less at first."
							}
						</div>
					</div>
				</div>
			</div>

			<div className={cardClass}>
				<CardHeader
					icon={ArrowLeftRight}
					title="What you share and get"
					intro="Each item follows its switch in the Sharing and Downloads tabs."
				/>
				<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
					<div className="p-3 bg-muted/50 rounded-lg space-y-2">
						<div className="flex items-center gap-2 text-sm font-medium">
							<Layers className="w-4 h-4 text-muted-foreground" />
							Shared with strangers
						</div>
						{state.shared.map((entry) => (
							<div
								key={entry.kind}
								className="flex items-center justify-between gap-2 text-xs"
							>
								<span>{entry.label}</span>
								<StatusBadge
									status={
										entry.on && state.enabled
											? "active"
											: entry.on
												? "waiting"
												: "off"
									}
									label={
										entry.on && state.enabled
											? "Shared"
											: entry.on
												? "Once joined"
												: "Not shared"
									}
								/>
							</div>
						))}
						<div className="text-xs text-muted-foreground">
							Torrents are named by hash only.
						</div>
					</div>
					<div className="p-3 bg-muted/50 rounded-lg space-y-2">
						<div className="flex items-center gap-2 text-sm font-medium">
							<EyeOff className="w-4 h-4 text-muted-foreground" />
							Never shared with strangers
						</div>
						<ul className="text-xs text-muted-foreground space-y-1 list-disc pl-4">
							<li>
								Readable titles. Release facts carry a digest of
								each title instead.
							</li>
							<li>
								Private trackers, private torrents and every
								custom indexer.
							</li>
							<li>
								This instance&apos;s name, its meshes and
								members, backups, have lists and notifications.
							</li>
						</ul>
					</div>
				</div>
				{state.enabled && state.features && state.modes && (
					<FeatureTiles
						features={state.features}
						status={status}
						modes={state.modes}
					/>
				)}
			</div>

			<div className={cardClass}>
				<CardHeader
					icon={HardDrive}
					title="What you give"
					intro="Disk space and upload this instance lends the global mesh."
				/>
				<div className="space-y-2">
					<div className="text-sm font-medium">Disk space</div>
					<p className="text-xs text-muted-foreground">
						Disk space Kinora may use to keep other nodes&apos;
						shared entries. More helps the global mesh.
						{status &&
							` ${formatBytes(status.storage_bytes)} of ${formatBytes(status.storage_cap_bytes)} in use.`}
					</p>
					<p className="text-xs text-muted-foreground">
						Other nodes&apos; malware reports, dead torrent reports,
						download speeds, release facts and who has which
						torrent, kept for this node&apos;s share of the global
						index. Nothing of yours, and no files.
					</p>
					<SpacePresetPicker
						value={state.store_cap_mb}
						unit="MB"
						presets={STORE_PRESETS}
						min={state.min_cap_mb}
						max={state.max_cap_mb}
						largerUnit
						disabled={saveMutation.isPending}
						onSave={(value) =>
							saveMutation.mutate({
								enabled: state.enabled,
								store_cap_mb: value,
							})
						}
					/>
				</div>
				<div className="space-y-2">
					<div className="text-sm font-medium">
						Upload to strangers
					</div>
					{state.modes?.serve_mode !== "invite_global" && (
						<p className="text-xs text-muted-foreground">
							Strangers do not download from this instance now.
							Choose Private and global under Let members download
							from me in Downloads to allow it.
						</p>
					)}
					<MeshServeLimits state={state} />
				</div>
			</div>

			<div className={cardClass}>
				<CardHeader
					icon={Activity}
					title="Status"
					status={health.status}
					statusTitle={health.text}
					intro={health.text}
				/>
				{status ? (
					<div className="grid grid-cols-1 md:grid-cols-3 gap-4">
						<StatusTile
							icon={Link2}
							label="Connected"
							value={`${status.connected} of at most ${status.max_connections}`}
							detail={`Nodes this instance talks to now. ${status.kept} stay open as neighbors.`}
						/>
						<StatusTile
							icon={Users}
							label="Nodes known"
							value={String(status.known)}
							detail={`Other nodes heard of, ${status.verified} reached directly.`}
						/>
						<StatusTile
							icon={HardDrive}
							label="Disk space used"
							value={`${formatBytes(status.storage_bytes)} of ${formatBytes(status.storage_cap_bytes)}`}
							detail={`Entries kept for other nodes, plus ${status.providers_held} offer(s) held in memory.`}
						/>
					</div>
				) : (
					<p className="text-sm text-muted-foreground">
						{state.enabled
							? "Shows here once the mesh node reports."
							: "Shows here once this instance joins."}
					</p>
				)}
			</div>

			{status && (
				<div className={cardClass}>
					<CardHeader
						icon={Wrench}
						title="Network details"
						intro="Technical figures for the global index, each with what it means."
					/>
					<div className="grid grid-cols-1 md:grid-cols-3 gap-4">
						<StatusTile
							icon={Gauge}
							label="Copies of each entry"
							value={String(status.k)}
							detail={`How many nodes keep each entry, so it survives nodes leaving. Kinora picks ${status.k_floor} to ${status.k_ceiling} from how often nodes leave.`}
						/>
						<StatusTile
							icon={Shuffle}
							label="Chance a node leaves before the next refresh"
							value={churnText(status)}
							detail={`Visits last about ${formatDuration(status.mean_session_seconds)}, and ${Math.round(status.return_rate * 100)}% of nodes that leave come back in time.`}
						/>
						<StatusTile
							icon={Layers}
							label="Parts of the index kept here"
							value={`${status.shards_held} of ${status.shard_count}`}
							detail={`The index is split into parts. ${entries(status.records_held)} kept for others, ${status.own_records} of this instance's own.${heldShareText(status.held_share)}`}
						/>
						<StatusTile
							icon={Search}
							label="Lookups"
							value={String(status.lookups)}
							detail={`Searches of the index, taking ${status.average_rounds ?? 0} round(s) of asking nodes on average.`}
						/>
						<StatusTile
							icon={Radio}
							label="Busy answers"
							value={`${status.busy_sent} sent, ${status.busy_received} received`}
							detail="Times a node was too busy to answer and asked to try later."
						/>
						<StatusTile
							icon={ArrowLeftRight}
							label="Syncs with neighbors"
							value={String(status.syncs)}
							detail={`Comparisons of kept entries with neighbors. ${entries(status.records_refused)} refused${status.sync_splits ? `, ${status.sync_splits} large comparison(s) split and tried again` : ""}.`}
						/>
						<StatusTile
							icon={HardDriveUpload}
							label="Offers kept across a restart"
							value={String(status.providers_restored ?? 0)}
							detail="Offers to share torrents this node held before its last restart."
						/>
						<StatusTile
							icon={Globe}
							label="Public trackers"
							value={
								status.tracker.at
									? `${status.tracker.answered} of ${status.tracker.trackers ?? 0} answered`
									: "Not asked yet"
							}
							detail={
								status.tracker.at
									? `How nodes find each other. Asked ${relativeTime(status.tracker.at)}, listing ${status.tracker.addresses} address(es).`
									: "How nodes find each other."
							}
						/>
					</div>
				</div>
			)}
		</>
	);
}
