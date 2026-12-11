"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import {
	getMusicPreferences,
	MUSIC_LIBRARY_KEY,
	setMusicPreferences,
	type GainMode,
} from "@/lib/api/musicLibrary";
import { clearGainCache } from "@/lib/playback/replayGain";

export const GAIN_OPTIONS: SelectOption<GainMode>[] = [
	{
		value: "track",
		label: "Even out every song",
		description: "Each song plays at the same loudness.",
	},
	{
		value: "album",
		label: "Even out albums",
		description: "Albums keep the loudness steps between their songs.",
	},
	{
		value: "off",
		label: "Off",
		description: "Songs play at the loudness of their files.",
	},
];

const PREFERENCES_KEY = [MUSIC_LIBRARY_KEY, "preferences"];

// The ReplayGain mode of the active profile. It saves at once and applies to the playing
// song without restarting it. Nothing shows when the server refuses to read the setting.
export default function ReplayGainSetting({
	dropdownClass,
	framed = true,
}: {
	dropdownClass?: string;
	// Draws the setting as a card of its own, as in the profile editor.
	framed?: boolean;
}) {
	const queryClient = useQueryClient();
	// Accounts that cannot play music are refused, and the setting stays hidden for them.
	const { data, isError } = useQuery({
		queryKey: PREFERENCES_KEY,
		queryFn: getMusicPreferences,
		staleTime: 5 * 60 * 1000,
		retry: false,
	});
	const [saving, setSaving] = useState(false);
	const [error, setError] = useState<string | null>(null);
	if (isError) return null;

	const change = async (mode: GainMode) => {
		setSaving(true);
		setError(null);
		try {
			const saved = await setMusicPreferences(mode);
			queryClient.setQueryData(PREFERENCES_KEY, saved);
			clearGainCache();
		} catch (cause) {
			setError(apiErrorMessage(cause, "The setting could not be saved."));
		} finally {
			setSaving(false);
		}
	};

	const body = (
		<>
			<div>
				<p className="font-medium">Music volume levelling</p>
				<p className="text-sm text-muted-foreground">
					Uses the ReplayGain loudness of each song so songs play at a
					similar volume.
				</p>
			</div>
			<div style={{ maxWidth: 360 }}>
				<SelectDropdown
					value={data?.replayGainMode ?? "track"}
					options={GAIN_OPTIONS}
					onChange={(mode) => void change(mode)}
					disabled={saving || !data}
					ariaLabel="Music volume levelling"
					className={dropdownClass}
				/>
			</div>
			{error && (
				<p role="alert" className="text-sm text-destructive">
					{error}
				</p>
			)}
		</>
	);
	return framed ? (
		<section
			aria-label="Music volume levelling"
			className="space-y-4 p-5 rounded-xl border border-border bg-card"
		>
			{body}
		</section>
	) : (
		<div className="space-y-2">{body}</div>
	);
}
