"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Flame, Sprout } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import SelectDropdown from "@/components/SelectDropdown";
import {
	MeshBounds,
	MeshSeedHelpEntry,
	MeshSeedHelpScope,
	MeshSeedHelpState,
	MeshServeSettings,
	MeshServingState,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_REFRESH_MS,
	MeshStatus,
	StatusBadge,
	StopSlider,
	SwitchRow,
	boundedStops,
	cardClass,
	errorDetail,
	inputClass,
} from "./meshUtils";
import { formatBytes, parseUtc, relativeTime } from "@/lib/format";

export const SERVING_QUERY_KEY = [...MESH_QUERY_KEY, "serving"];

// Each seed help state as one of the three badge states. The specific label shows beside it.
const STATE_STATUS: Record<MeshSeedHelpState, MeshStatus> = {
	queued: "waiting",
	fetching: "waiting",
	checking: "waiting",
	seeding: "active",
	stopped: "off",
	off: "off",
	removed: "off",
	failed: "off",
};

// A badge beside a row for why seed help took it on. A member's request needs none.
const REASON_BADGES: Partial<Record<MeshSeedHelpEntry["reason"], string>> = {
	rare: "Rare",
	resume: "Resumed",
};

interface SeedSwitch {
	key: "seed_help_mode" | "seed_help_rare";
	label: string;
	summary: string;
	description: string;
	icon: LucideIcon;
}

const SEED_SWITCHES: SeedSwitch[] = [
	{
		key: "seed_help_mode",
		label: "Seed help",
		summary: "Seeds a library release again when a member asks for it.",
		description:
			"The public torrent is added again, pointed at the library files. It seeds only when a recheck finds every piece, and is otherwise removed without touching a file. Needs Let members download from me.",
		icon: Sprout,
	},
	{
		key: "seed_help_rare",
		label: "Keep rare releases alive",
		summary:
			"Re-adds a library release with few seeders while a member downloads it.",
		description: "This happens without waiting for the member to ask.",
		icon: Flame,
	},
];

type DraftKey =
	| "seed_help_max_torrents"
	| "seed_help_stop_hours"
	| "seed_help_stop_ratio";

// Upload cap stops in GB between the bounds the backend sends, close together at the low
// end. The null stop is Unlimited.
const UPLOAD_CAP_LADDER_GB = [
	2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000,
];

function capText(gb: number | null): string {
	return gb === null ? "Unlimited" : `${gb} GB`;
}

// Seed help switches, its caps and stop rule, and every torrent it re-added.
export default function MeshSeedHelpCard({
	serve,
	meshEnabled,
}: {
	serve: MeshServeSettings;
	meshEnabled: boolean;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [drafts, setDrafts] = useState<Partial<Record<DraftKey, string>>>({});
	// The upload cap moved on the slider, undefined while it shows the saved cap.
	const [capDraft, setCapDraft] = useState<number | null | undefined>(
		undefined,
	);

	const { data: serving } = useQuery({
		queryKey: SERVING_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/serving");
			return response.data as MeshServingState;
		},
		refetchInterval: MESH_REFRESH_MS,
	});

	const saveMutation = useMutation({
		mutationFn: async (body: MeshServeSettings) => {
			await api.put("/mesh/serve", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			setDrafts({});
			setCapDraft(undefined);
		},
		onError: (error: any) => {
			toast.error("Couldn't change seed help", {
				description: errorDetail(error),
			});
			setDrafts({});
			setCapDraft(undefined);
		},
	});

	const shown = (key: DraftKey) => {
		const draft = drafts[key];
		if (draft !== undefined) return draft;
		const value = serve[key];
		return value === null ? "" : String(value);
	};

	const saveField = (key: DraftKey) => {
		const draft = drafts[key];
		if (draft === undefined) return;
		const optional =
			key === "seed_help_stop_hours" || key === "seed_help_stop_ratio";
		const trimmed = draft.trim();
		const value = trimmed === "" && optional ? null : Number(trimmed);
		if (value !== null && !Number.isFinite(value)) {
			setDrafts({});
			return;
		}
		if (value === serve[key]) {
			setDrafts({});
			return;
		}
		saveMutation.mutate({ ...serve, [key]: value });
	};

	const checked = (key: SeedSwitch["key"]) =>
		key === "seed_help_mode"
			? serve.seed_help_mode === "invite"
			: serve.seed_help_rare;

	const numberField = (
		key: DraftKey,
		label: string,
		help: string,
		step: string,
		{ min, max }: MeshBounds,
	) => (
		<div className="p-3 bg-muted/50 rounded-lg space-y-2">
			<label htmlFor={`mesh-${key}`} className="text-sm font-medium">
				{label}
			</label>
			<input
				id={`mesh-${key}`}
				type="number"
				min={min}
				max={max}
				step={step}
				value={shown(key)}
				disabled={saveMutation.isPending}
				onChange={(e) =>
					setDrafts((current) => ({
						...current,
						[key]: e.target.value,
					}))
				}
				onBlur={() => saveField(key)}
				onKeyDown={(e) => {
					if (e.key === "Enter") saveField(key);
				}}
				className={`w-24 ${inputClass}`}
			/>
			<div className="text-xs text-muted-foreground">{help}</div>
		</div>
	);

	const entries = serving?.seed_help ?? [];
	const windowDays = serving?.fairness_days ?? 30;

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Sprout}
				title="Seed help"
				status={
					!meshEnabled || serve.seed_help_mode === "off"
						? "off"
						: entries.some((entry) => entry.state === "seeding")
							? "active"
							: "waiting"
				}
				intro="Seed library releases again for members. Private torrents are never re-added, and no file is ever deleted."
			/>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				{SEED_SWITCHES.map((entry) => {
					const on = checked(entry.key);
					return (
						<SwitchRow
							key={entry.key}
							checked={on}
							disabled={saveMutation.isPending}
							onToggle={() =>
								saveMutation.mutate(
									entry.key === "seed_help_mode"
										? {
												...serve,
												seed_help_mode: on
													? "off"
													: "invite",
											}
										: { ...serve, seed_help_rare: !on },
								)
							}
							icon={entry.icon}
							label={entry.label}
							summary={entry.summary}
							details={<p>{entry.description}</p>}
						/>
					);
				})}

				{serving && (
					<>
						<div className="p-3 bg-muted/50 rounded-lg space-y-2">
							<label
								htmlFor="mesh-seed-help-scope"
								className="text-sm font-medium"
							>
								Torrents seed help may use
							</label>
							<SelectDropdown<MeshSeedHelpScope>
								id="mesh-seed-help-scope"
								value={serve.seed_help_scope}
								disabled={saveMutation.isPending}
								options={serving.seed_help_scopes}
								onChange={(value) =>
									saveMutation.mutate({
										...serve,
										seed_help_scope: value,
									})
								}
								className="w-64 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
							/>
							<div className="text-xs text-muted-foreground">
								The first resumes stopped torrents this instance
								downloaded that are still in qBittorrent, and
								never touches torrents you removed. The second
								also re-adds library releases that are no longer
								in qBittorrent.
							</div>
						</div>

						{numberField(
							"seed_help_max_torrents",
							"Re-added torrents at most",
							"How many re-added torrents may exist at once. They use library files, so they take no extra disk space.",
							"1",
							serving.seed_help_bounds.seed_help_max_torrents,
						)}
						<div className="p-3 bg-muted/50 rounded-lg space-y-2">
							<div className="text-sm font-medium">
								Upload cap per {windowDays} days
							</div>
							<StopSlider
								stops={boundedStops(
									UPLOAD_CAP_LADDER_GB,
									serving.seed_help_bounds
										.seed_help_upload_cap_gb,
								)}
								value={
									capDraft === undefined
										? serve.seed_help_upload_cap_gb
										: capDraft
								}
								format={capText}
								endLabel="Unlimited"
								ariaLabel={`Upload cap per ${windowDays} days`}
								disabled={saveMutation.isPending}
								onChange={setCapDraft}
								onRelease={(stop) => {
									if (stop === serve.seed_help_upload_cap_gb)
										setCapDraft(undefined);
									else
										saveMutation.mutate({
											...serve,
											seed_help_upload_cap_gb: stop,
										});
								}}
							/>
							<div className="text-xs text-muted-foreground">
								Re-added torrents pause after uploading this
								much in all.
							</div>
						</div>
						{numberField(
							"seed_help_stop_hours",
							"Stop after hours of seeding",
							"Leave empty to seed without a time limit.",
							"1",
							serving.seed_help_bounds.seed_help_stop_hours,
						)}
						{numberField(
							"seed_help_stop_ratio",
							"Stop at ratio",
							"Upload divided by the release size. Leave empty for no limit.",
							"0.1",
							serving.seed_help_bounds.seed_help_stop_ratio,
						)}

						<div className="p-3 bg-muted/50 rounded-lg space-y-2">
							<label
								htmlFor="mesh-seed-help-stop-action"
								className="text-sm font-medium"
							>
								When the stop rule is reached
							</label>
							<SelectDropdown<string>
								id="mesh-seed-help-stop-action"
								value={serve.seed_help_stop_action}
								disabled={saveMutation.isPending}
								options={serving.seed_help_stop_actions}
								onChange={(value) =>
									saveMutation.mutate({
										...serve,
										seed_help_stop_action: value,
									})
								}
								className="w-64 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
							/>
							<div className="text-xs text-muted-foreground">
								The library files stay either way.
							</div>
						</div>
					</>
				)}
			</div>

			<div className="space-y-2">
				<div className="text-sm font-medium">Re-added torrents</div>
				{entries.length === 0 ? (
					<p className="text-sm text-muted-foreground">
						None yet. Torrents show here once a member asks for a
						library release.
					</p>
				) : (
					entries.map((entry) => (
						<div
							key={entry.info_hash}
							className="flex items-start gap-3 p-3 rounded-lg text-sm bg-muted/50"
						>
							<div className="flex-1 min-w-0">
								<div className="flex flex-wrap items-center gap-2">
									<span className="font-medium break-words">
										{entry.title ||
											`Torrent ${entry.info_hash.slice(0, 8)}`}
									</span>
									<StatusBadge
										status={STATE_STATUS[entry.state]}
										label={entry.state_label}
									/>
									{REASON_BADGES[entry.reason] && (
										<span className="px-2 py-0.5 rounded-full text-xs bg-muted text-muted-foreground">
											{REASON_BADGES[entry.reason]}
										</span>
									)}
									{entry.mesh_name && (
										<span className="text-xs text-muted-foreground">
											{entry.mesh_name}
										</span>
									)}
								</div>
								{entry.detail && (
									<div className="text-xs text-muted-foreground mt-0.5 break-words">
										{entry.detail}
									</div>
								)}
								<div className="text-xs text-muted-foreground mt-0.5">
									{entry.requested_by
										? `Asked by ${entry.requested_by}. `
										: ""}
									Uploaded {formatBytes(entry.uploaded)}
								</div>
							</div>
							<span
								className="text-xs text-muted-foreground flex-shrink-0"
								title={parseUtc(
									entry.requested_at,
								).toLocaleString()}
							>
								{relativeTime(entry.requested_at)}
							</span>
						</div>
					))
				)}
			</div>
		</div>
	);
}
