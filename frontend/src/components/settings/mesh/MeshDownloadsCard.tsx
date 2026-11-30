"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	Gauge,
	HardDriveUpload,
	ListChecks,
	SlidersHorizontal,
	TrendingUp,
	Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	MeshGlobalMode,
	MeshOption,
	MeshGlobalState,
	MeshPeerModes,
	MeshServeSettings,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_STATUS_REFRESH_MS,
	SwitchRow,
	cardClass,
	errorDetail,
} from "./meshUtils";
import { GLOBAL_QUERY_KEY } from "./MeshGlobalCard";
import { serveLimitsSummary } from "./MeshServeLimits";

interface ModeSwitch {
	key: keyof MeshPeerModes;
	label: string;
	summary: string;
	description: string;
	icon: LucideIcon;
}

const MODE_SWITCHES: ModeSwitch[] = [
	{
		key: "have_mode",
		label: "Share my have list",
		summary:
			"Tells members which torrents this instance has, by hash only.",
		description:
			"The list includes where qBittorrent accepts peers. Torrents from private sources or with the private flag are never listed.",
		icon: ListChecks,
	},
	{
		key: "peers_mode",
		label: "Use mesh peers",
		summary: "Adds members who have a torrent as peers to that download.",
		description:
			"Fastest members come first while the torrent has room. The profile still picks the release, private torrents never get peers, and no peer is banned.",
		icon: Users,
	},
];

interface ServeSwitch {
	key: "serve_mode" | "raise_upload_slots";
	label: string;
	summary: string;
	description: string;
	icon: LucideIcon;
}

const SERVE_SWITCHES: ServeSwitch[] = [
	{
		key: "serve_mode",
		label: "Let members download from me",
		summary: "Lets members join torrents this instance seeds or downloads.",
		description:
			"Members ask by hash only. Torrents from private sources or with the private flag are never named.",
		icon: HardDriveUpload,
	},
	{
		key: "raise_upload_slots",
		label: "Raise upload slots for members",
		summary:
			"Gives members more upload room while they download from this instance.",
		description:
			"Lifts that torrent's upload limit and adds a few upload slots in qBittorrent, then puts the old values back. Members who gave the most come first when slots run out. Needs Let members download from me, and never applies to strangers.",
		icon: TrendingUp,
	},
];

// What the Private and global choice adds, shown in the switch's Details.
const GLOBAL_MODE_TEXT: Record<"peers_mode" | "serve_mode", string> = {
	peers_mode:
		"With Private and global, a download from a public built-in site also asks strangers who has it, under a one-time key, and adds those that agree once members took their room. Private torrents and custom indexers are never asked about.",
	serve_mode:
		"With Private and global, strangers may also download torrents from public built-in sites, and members always come first. Private trackers, private torrents, custom indexers and anything learned from the mesh are never offered.",
};

// The invite and the invite and global choice for mesh peers and serving, shown once the switch is on.
function GlobalModeChoice({
	value,
	options,
	globalOn,
	disabled,
	onChange,
}: {
	value: MeshGlobalMode;
	options: MeshOption[];
	globalOn: boolean;
	disabled: boolean;
	onChange: (value: MeshGlobalMode) => void;
}) {
	if (value === "off") return null;
	return (
		<div className="space-y-1">
			<div className="flex flex-wrap items-center gap-2">
				{options.map((option) => (
					<button
						key={option.value}
						type="button"
						disabled={disabled}
						onClick={() => onChange(option.value)}
						className={`px-2 py-0.5 rounded-full text-xs cursor-pointer disabled:opacity-50 ${
							value === option.value
								? "bg-primary/10 text-primary"
								: "bg-muted text-muted-foreground"
						}`}
					>
						{option.label}
					</button>
				))}
			</div>
			{value === "invite_global" && (
				<div className="flex items-center gap-1 text-xs text-yellow-500">
					<AlertTriangle className="w-3 h-3" />
					{globalOn
						? "Includes strangers. Treat what they send as hints."
						: "Does nothing until this instance joins the global mesh."}
				</div>
			)}
		</div>
	);
}

// Switches for the have list, mesh peers, serving members and raised upload slots, with the
// limits for strangers shown as a summary that links to the Global tab.
export default function MeshDownloadsCard({
	modes,
	globalModeOptions,
	serve,
}: {
	modes: MeshPeerModes;
	globalModeOptions: MeshOption[];
	serve: MeshServeSettings;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();

	const { data: globalState } = useQuery({
		queryKey: GLOBAL_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/global");
			return response.data as MeshGlobalState;
		},
		refetchInterval: MESH_STATUS_REFRESH_MS,
	});
	const globalOn = Boolean(globalState?.enabled);

	const onError = (error: any) => {
		toast.error("Couldn't change the download settings", {
			description: errorDetail(error),
		});
	};

	const modeMutation = useMutation({
		mutationFn: async (body: MeshPeerModes) => {
			await api.put("/mesh/peers", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError,
	});

	const serveMutation = useMutation({
		mutationFn: async (body: MeshServeSettings) => {
			await api.put("/mesh/serve", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError,
	});

	const pending = modeMutation.isPending || serveMutation.isPending;

	const serveChecked = (key: ServeSwitch["key"]) =>
		key === "serve_mode"
			? serve.serve_mode !== "off"
			: serve.raise_upload_slots;

	const details = (
		description: string,
		globalKey?: ServeSwitch["key"] | keyof MeshPeerModes,
	) => (
		<>
			<p>{description}</p>
			{(globalKey === "peers_mode" || globalKey === "serve_mode") && (
				<p>{GLOBAL_MODE_TEXT[globalKey]}</p>
			)}
		</>
	);

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Gauge}
				title="Downloads"
				intro="Members help each other download faster. These only add peers, and the profile still picks the release."
			/>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				{MODE_SWITCHES.map((entry) => {
					const checked = modes[entry.key] !== "off";
					return (
						<SwitchRow
							key={entry.key}
							checked={checked}
							disabled={pending}
							onToggle={() =>
								modeMutation.mutate({
									...modes,
									[entry.key]: checked ? "off" : "invite",
								})
							}
							icon={entry.icon}
							label={entry.label}
							summary={entry.summary}
							details={details(entry.description, entry.key)}
						>
							{entry.key === "peers_mode" && (
								<GlobalModeChoice
									value={modes.peers_mode}
									options={globalModeOptions}
									globalOn={globalOn}
									disabled={pending}
									onChange={(value) =>
										modeMutation.mutate({
											...modes,
											peers_mode: value,
										})
									}
								/>
							)}
						</SwitchRow>
					);
				})}
				{SERVE_SWITCHES.map((entry) => {
					const checked = serveChecked(entry.key);
					return (
						<SwitchRow
							key={entry.key}
							checked={checked}
							disabled={pending}
							onToggle={() =>
								serveMutation.mutate(
									entry.key === "serve_mode"
										? {
												...serve,
												serve_mode: checked
													? "off"
													: "invite",
											}
										: {
												...serve,
												raise_upload_slots: !checked,
											},
								)
							}
							icon={entry.icon}
							label={entry.label}
							summary={entry.summary}
							details={details(entry.description, entry.key)}
						>
							{entry.key === "serve_mode" && (
								<GlobalModeChoice
									value={serve.serve_mode}
									options={globalModeOptions}
									globalOn={globalOn}
									disabled={pending}
									onChange={(value) =>
										serveMutation.mutate({
											...serve,
											serve_mode: value,
										})
									}
								/>
							)}
							{entry.key === "serve_mode" &&
								serve.serve_mode === "invite_global" &&
								globalState && (
									<div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
										<SlidersHorizontal className="w-3 h-3" />
										<span>
											{serveLimitsSummary(globalState)}
										</span>
									</div>
								)}
						</SwitchRow>
					);
				})}
			</div>
			<p className="text-xs text-muted-foreground">
				Confirmations and download speed, which break ties between
				equally scored releases, are in the Sharing tab.
			</p>
		</div>
	);
}
