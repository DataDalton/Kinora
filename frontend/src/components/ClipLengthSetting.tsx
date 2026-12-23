"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Scissors } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { CLIPS_QUERY_KEY } from "@/lib/api/playerExtras";

export const CLIP_LENGTH_SETTING = "playback_clip_max_seconds";
const settingQueryKey = ["settings", CLIP_LENGTH_SETTING];
const DEFAULT_SECONDS = 60;

function lengthLabel(seconds: number): string {
	if (seconds < 60) return `${seconds} seconds`;
	const minutes = seconds / 60;
	return minutes === 1 ? "1 minute" : `${minutes} minutes`;
}

const LENGTH_OPTIONS: SelectOption<number>[] = [
	10, 15, 30, 45, 60, 90, 120, 180, 300, 600,
].map((seconds) => ({ value: seconds, label: lengthLabel(seconds) }));

// The longest clip viewers may cut in the player. Only administrators read and change it.
export default function ClipLengthSetting() {
	const queryClient = useQueryClient();
	const { data, isPending, isError } = useQuery<number>({
		queryKey: settingQueryKey,
		queryFn: async () => {
			const response = await api.get(`/settings/${CLIP_LENGTH_SETTING}`);
			return Number(response.data.value ?? DEFAULT_SECONDS);
		},
		retry: false,
	});
	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: async (seconds: number) => {
			await api.put(`/settings/${CLIP_LENGTH_SETTING}`, {
				value: String(seconds),
			});
		},
		onSuccess: () => {
			void queryClient.invalidateQueries({ queryKey: settingQueryKey });
			void queryClient.invalidateQueries({ queryKey: CLIPS_QUERY_KEY });
		},
	});

	if (isError) return null;
	const value = data ?? DEFAULT_SECONDS;
	const options = LENGTH_OPTIONS.some((option) => option.value === value)
		? LENGTH_OPTIONS
		: [...LENGTH_OPTIONS, { value, label: lengthLabel(value) }].sort(
				(first, second) => first.value - second.value,
			);

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<Scissors className="w-4 h-4" />
				Longest clip
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				How long a clip viewers cut from a movie or episode in the
				player may be. The server cuts it at low priority, as for device
				downloads.
			</p>
			{isPending ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="flex flex-wrap items-center gap-2">
					<div style={{ width: 200 }}>
						<SelectDropdown
							value={value}
							options={options}
							onChange={(seconds) => save.mutate(seconds)}
							ariaLabel="Longest clip"
							disabled={save.isPending}
							className="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border text-sm text-left cursor-pointer disabled:opacity-50"
						/>
					</div>
					{save.isPending && (
						<Loader2 className="w-4 h-4 animate-spin text-primary" />
					)}
				</div>
			)}
			{save.isError && (
				<p className="text-sm text-destructive mt-2">
					{apiErrorMessage(
						save.error,
						"The length could not be saved.",
					)}
				</p>
			)}
		</div>
	);
}
