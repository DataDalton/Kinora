"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, MonitorPlay } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import SelectDropdown from "@/components/SelectDropdown";
import {
	benchmarksQueryKey,
	formatRunDate,
	useBenchmarks,
} from "@/lib/conversionBenchmarks";

const settingKey = "playback_max_conversions";
const settingQueryKey = ["settings", settingKey];
const automatic = "auto";

// Upper bound for the input. The server accepts any non-negative whole number.
const maxConversionsInput = 32;

type Mode = "auto" | "fixed";

export default function PlaybackConversionSettings() {
	const queryClient = useQueryClient();
	const [mode, setMode] = useState<Mode>("auto");
	const [draft, setDraft] = useState("");
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState(false);
	const { data: benchmarks } = useBenchmarks();
	const limit = benchmarks?.limit;

	// Reading app settings needs the admin permission. Other users see nothing here.
	const {
		data: storedValue,
		isPending: loading,
		isError,
	} = useQuery<string>({
		queryKey: settingQueryKey,
		queryFn: async () => {
			const response = await api.get(`/settings/${settingKey}`);
			return String(response.data.value ?? "");
		},
		retry: false,
	});

	// The draft restarts from the stored value each time the stored value changes.
	const [draftSource, setDraftSource] = useState<string | undefined>(
		undefined,
	);
	if (storedValue !== draftSource) {
		setDraftSource(storedValue);
		if (storedValue !== undefined) {
			const isAutomatic = storedValue.toLowerCase() === automatic;
			setMode(isAutomatic ? "auto" : "fixed");
			setDraft(isAutomatic ? String(limit?.streams ?? 2) : storedValue);
		}
	}

	const updateMutation = useMutation({
		mutationFn: async (value: string) => {
			await api.put(`/settings/${settingKey}`, { value });
		},
		onSuccess: () => {
			setError(null);
			setSaved(true);
			setTimeout(() => setSaved(false), 3000);
			queryClient.invalidateQueries({ queryKey: settingQueryKey });
			queryClient.invalidateQueries({ queryKey: benchmarksQueryKey });
		},
		onError: (err: unknown) => {
			setSaved(false);
			setError(apiErrorMessage(err, "Failed to save the limit"));
		},
	});

	const parsed = Number(draft);
	const valid =
		mode === "auto" ||
		(draft.trim() !== "" &&
			Number.isInteger(parsed) &&
			parsed >= 0 &&
			parsed <= maxConversionsInput);
	const nextValue = mode === "auto" ? automatic : String(parsed);
	const changed = nextValue !== storedValue?.toLowerCase();

	if (isError) return null;

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<MonitorPlay className="w-4 h-4" />
				Conversions while playing
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				Most videos the server converts at the same time for the player.
				Files that play as they are never count. A viewer who starts one
				more conversion sees that the server is busy. Automatic sets the
				limit from the newest benchmark. A number of 0 means no limit.
			</p>
			{loading ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="flex flex-wrap items-center gap-2">
					<div className="w-48">
						<SelectDropdown<Mode>
							value={mode}
							onChange={setMode}
							ariaLabel="Conversion limit mode"
							options={[
								{ value: "auto", label: "Automatic" },
								{ value: "fixed", label: "Fixed number" },
							]}
						/>
					</div>
					{mode === "fixed" && (
						<input
							type="number"
							min={0}
							max={maxConversionsInput}
							step={1}
							value={draft}
							onChange={(e) => setDraft(e.target.value)}
							aria-label="Conversions while playing"
							className="w-24 px-3 py-2 rounded-lg bg-background border border-border text-sm focus:outline-none"
						/>
					)}
					<button
						onClick={() => updateMutation.mutate(nextValue)}
						disabled={
							!valid || !changed || updateMutation.isPending
						}
						className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed"
					>
						{updateMutation.isPending && (
							<Loader2 className="w-4 h-4 animate-spin" />
						)}
						Save
					</button>
					{saved && (
						<span className="text-sm text-green-800 dark:text-green-200">
							Saved
						</span>
					)}
				</div>
			)}
			{mode === "auto" && limit?.automatic && (
				<p className="text-sm text-muted-foreground mt-2">
					{limit.benchmarkRunId
						? `The newest benchmark from ${formatRunDate(limit.measuredAt)} allows ${limit.streams} conversions at once. An HDR conversion counts as ${(limit.weights.hdr ?? 1).toFixed(1)}.`
						: `No benchmark has run yet, so the limit is ${limit.streams}. Run the benchmark below to size it to this server.`}
				</p>
			)}
			{!valid && !loading && (
				<p className="text-sm text-destructive mt-2">
					Enter a whole number from 0 to {maxConversionsInput}.
				</p>
			)}
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
		</div>
	);
}
