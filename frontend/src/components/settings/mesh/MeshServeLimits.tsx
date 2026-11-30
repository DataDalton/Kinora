"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Gauge, Save, SlidersHorizontal } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	MeshGlobalCap,
	MeshGlobalServeCaps,
	MeshGlobalState,
	MeshServeMeasure,
	MeshServeReason,
} from "@/types/mesh";
import {
	MESH_QUERY_KEY,
	StopSlider,
	boundedStops,
	errorDetail,
	smallButtonClass,
} from "./meshUtils";
import { formatRateKib, formatSpeed, relativeTime } from "@/lib/format";

type LimitMode = "auto" | "custom";
type CapKey = keyof MeshGlobalServeCaps;

// Upload rate stops in KB/s between the bounds the backend sends, close together at the low
// end. The null stop is Unlimited.
const UPLOAD_LADDER_KIB = [
	32, 64, 128, 256, 512, 1024, 2048, 3072, 4096, 5120, 6144, 8192, 10240,
	12288, 15360, 20480, 25600, 30720, 40960, 51200, 61440, 76800,
];

// Stops from the backend's min to one under its max, then null, which holds the max itself.
function countStops({ min, max }: MeshGlobalCap): (number | null)[] {
	return [
		...Array.from({ length: Math.max(max - min, 0) }, (_, i) => i + min),
		null,
	];
}

// A connection cap in words. Null, or the ceiling, is the most the node allows.
function countText(value: number | null, ceiling: number): string {
	return value === null || value >= ceiling
		? `${ceiling}, most allowed`
		: String(value);
}

// The custom caps in the order the form shows them.
const CAP_FIELDS: { key: CapKey; label: string }[] = [
	{ key: "global_serve_max_peers", label: "Strangers per torrent" },
	{
		key: "global_serve_max_torrents",
		label: "Torrents served to strangers at once",
	},
	{ key: "global_serve_upload_kib", label: "Upload per torrent" },
];

const REASON_TEXT: Record<MeshServeReason, string> = {
	own_upload: "this instance's own uploads",
	downloading: "a download in progress",
	cpu_busy: "a busy processor",
	disk_busy: "a busy disk",
	no_spare: "no spare upload",
};

// The automatic caps in effect, in words.
export function automaticText(measure: MeshServeMeasure | null): string {
	if (!measure) return "Measuring. Strangers get a small share until then.";
	if (measure.max_torrents === 0) return "No new strangers right now.";
	return `Up to ${measure.max_torrents} torrent(s), ${measure.max_peers} stranger(s) each, at ${measure.upload_kib} KB/s per torrent.`;
}

// One line naming the limits in use, for the Downloads tab.
export function serveLimitsSummary(state: MeshGlobalState): string {
	if (state.serve_limits.mode === "auto")
		return `Limits for strangers are automatic. ${automaticText(state.serve_limits.measure)}`;
	const caps = state.serve_caps;
	const count = (key: CapKey) => countText(caps[key].value, caps[key].max);
	const upload = caps.global_serve_upload_kib.value;
	return `Custom limits for strangers, ${count("global_serve_max_peers")} stranger(s) per torrent, ${count("global_serve_max_torrents")} torrent(s), ${upload === null ? "unlimited upload" : formatRateKib(upload)} per torrent.`;
}

// Automatic or custom limits on what strangers of the global mesh may download from this instance.
export default function MeshServeLimits({ state }: { state: MeshGlobalState }) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const caps = state.serve_caps;
	const limits = state.serve_limits;
	// Custom values moved on a slider, by cap. A cap with no entry shows its saved value.
	const [drafts, setDrafts] = useState<
		Partial<Record<CapKey, number | null>>
	>({});

	const saveMutation = useMutation({
		mutationFn: async (body: {
			mode: LimitMode;
			global_serve_max_peers: number | null;
			global_serve_max_torrents: number | null;
			global_serve_upload_kib: number | null;
		}) => {
			await api.put("/mesh/global/serving", body);
		},
		onSuccess: () => {
			setDrafts({});
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't change the limits for strangers", {
				description: errorDetail(error),
			});
		},
	});

	const shown = (key: CapKey): number | null =>
		key in drafts ? (drafts[key] ?? null) : caps[key].value;
	// A connection cap at its ceiling is stored as null, which follows the ceiling.
	const stored = (key: CapKey): number | null => {
		const value = shown(key);
		if (key === "global_serve_upload_kib") return value;
		return value !== null && value >= caps[key].max ? null : value;
	};

	const save = (mode: LimitMode) =>
		saveMutation.mutate({
			mode,
			global_serve_max_peers: stored("global_serve_max_peers"),
			global_serve_max_torrents: stored("global_serve_max_torrents"),
			global_serve_upload_kib: stored("global_serve_upload_kib"),
		});

	const measure = limits.measure;
	const modes: { value: LimitMode; label: string; icon: typeof Gauge }[] = [
		{ value: "auto", label: "Automatic", icon: Gauge },
		{ value: "custom", label: "Custom", icon: SlidersHorizontal },
	];

	return (
		<div className="space-y-3">
			<div className="flex flex-wrap items-center gap-2">
				{modes.map((mode) => {
					const Icon = mode.icon;
					return (
						<button
							key={mode.value}
							type="button"
							disabled={saveMutation.isPending}
							onClick={() =>
								mode.value !== limits.mode && save(mode.value)
							}
							className={`flex items-center gap-1 px-2 py-0.5 rounded-full text-xs cursor-pointer disabled:opacity-50 ${
								limits.mode === mode.value
									? "bg-primary/10 text-primary"
									: "bg-muted text-muted-foreground"
							}`}
						>
							<Icon className="w-3 h-3" />
							{mode.label}
						</button>
					);
				})}
			</div>

			{limits.mode === "auto" ? (
				<div className="space-y-1 text-xs text-muted-foreground">
					<p>
						Strangers only get upload this instance is not using.
						Kinora backs off while it downloads or the computer is
						busy.
					</p>
					<p className="text-sm text-foreground">
						{automaticText(measure)}
					</p>
					{measure && (
						<p>
							Upload seen at up to{" "}
							{formatSpeed(measure.capacity_bps)}, using{" "}
							{formatSpeed(measure.total_up_bps)} now
							{measure.reasons.length > 0 &&
								`, held back by ${measure.reasons
									.map((reason) => REASON_TEXT[reason])
									.join(", ")}`}
							. Measured{" "}
							{relativeTime(
								new Date(measure.at * 1000).toISOString(),
							)}
							.
						</p>
					)}
				</div>
			) : (
				<div className="space-y-3">
					{CAP_FIELDS.map((field) => {
						const upload = field.key === "global_serve_upload_kib";
						const ceiling = caps[field.key].max;
						return (
							<div key={field.key} className="space-y-1">
								<div className="text-xs text-muted-foreground">
									{field.label}
								</div>
								<StopSlider
									stops={
										upload
											? boundedStops(
													UPLOAD_LADDER_KIB,
													caps[field.key],
												)
											: countStops(caps[field.key])
									}
									value={stored(field.key)}
									format={(stop) =>
										upload
											? formatRateKib(stop)
											: countText(stop, ceiling)
									}
									endLabel={
										upload ? "Unlimited" : "Most allowed"
									}
									ariaLabel={field.label}
									disabled={saveMutation.isPending}
									onChange={(stop) =>
										setDrafts((current) => ({
											...current,
											[field.key]: stop,
										}))
									}
								/>
							</div>
						);
					})}
					<button
						type="button"
						className={smallButtonClass}
						disabled={
							Object.keys(drafts).length === 0 ||
							saveMutation.isPending
						}
						onClick={() => save("custom")}
					>
						<Save className="w-3 h-3" />
						Save
					</button>
				</div>
			)}
		</div>
	);
}
