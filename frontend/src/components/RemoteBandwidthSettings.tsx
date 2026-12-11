"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { REMOTE_BANDWIDTH_SETTING } from "@/lib/api/playbackQuality";

const settingQueryKey = ["settings", REMOTE_BANDWIDTH_SETTING];
const maxMegabits = 100000;

// The upload shared by every session playing from outside the local network.
export default function RemoteBandwidthSettings() {
	const queryClient = useQueryClient();
	const [draft, setDraft] = useState("");
	const [draftSource, setDraftSource] = useState<string | undefined>(
		undefined,
	);
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState(false);

	// Reading app settings needs the admin permission. Other users see nothing here.
	const {
		data: storedValue,
		isPending: loading,
		isError,
	} = useQuery<string>({
		queryKey: settingQueryKey,
		queryFn: async () => {
			const response = await api.get(
				`/settings/${REMOTE_BANDWIDTH_SETTING}`,
			);
			return String(response.data.value ?? "0");
		},
		retry: false,
	});
	if (storedValue !== draftSource) {
		setDraftSource(storedValue);
		if (storedValue !== undefined) setDraft(storedValue);
	}

	const updateMutation = useMutation({
		mutationFn: async (value: string) => {
			await api.put(`/settings/${REMOTE_BANDWIDTH_SETTING}`, { value });
		},
		onSuccess: () => {
			setError(null);
			setSaved(true);
			setTimeout(() => setSaved(false), 3000);
			queryClient.invalidateQueries({ queryKey: settingQueryKey });
		},
		onError: (err: unknown) => {
			setSaved(false);
			setError(apiErrorMessage(err, "Failed to save the limit"));
		},
	});

	const parsed = Number(draft);
	const valid =
		draft.trim() !== "" &&
		Number.isFinite(parsed) &&
		parsed >= 0 &&
		parsed <= maxMegabits;
	const changed = valid && String(parsed) !== storedValue;

	if (isError) return null;

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<Globe className="w-4 h-4" />
				Upload for viewers away from home
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				Megabits per second shared by everyone playing from outside the
				local network. Each new viewer gets what the others leave, and
				at least an even share. Videos above a viewer&apos;s share are
				converted down to it. 0 means no limit.
			</p>
			{loading ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="flex flex-wrap items-center gap-2">
					<input
						type="number"
						min={0}
						max={maxMegabits}
						step={1}
						value={draft}
						onChange={(e) => setDraft(e.target.value)}
						aria-label="Upload for viewers away from home in megabits per second"
						className="w-24 px-3 py-2 rounded-lg bg-background border border-border text-sm focus:outline-none"
					/>
					<span className="text-sm text-muted-foreground">Mbps</span>
					<button
						onClick={() => updateMutation.mutate(String(parsed))}
						disabled={!changed || updateMutation.isPending}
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
			{!valid && !loading && (
				<p className="text-sm text-destructive mt-2">
					Enter a number from 0 to {maxMegabits}.
				</p>
			)}
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
		</div>
	);
}
