"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Layers, Loader2, Play, Sparkles, X } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { playHref } from "@/components/player/PlayButtons";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	getPlaybackVersions,
	PLAYBACK_VERSIONS_QUERY_KEY,
	saveVersionChoice,
	type PlaybackVersion,
	type VersionMediaType,
} from "@/lib/api/playback";
import { apiErrorMessage } from "@/lib/apiError";
import { detectCapabilities } from "@/lib/playback/capabilities";

// The dropdown value that forgets the remembered version. File ids start at one.
const AUTOMATIC = 0;
const AUTOMATIC_DESCRIPTION = "Plays the best version this device handles";

export interface VersionChoiceState {
	versions: PlaybackVersion[];
	// The version Play starts, or undefined while the server's pick is loading.
	fileId: number | undefined;
	// Whether the profile picked a version that matches one of these.
	remembered: boolean;
	choose: (fileId: number | null) => void;
	saving: boolean;
	error: string | null;
}

// The version a movie or episode plays from this device, and a way to pick another. The server
// picks the default from the device's capabilities and the profile's remembered choice, so the
// query runs only when there is more than one version.
export function useVersionChoice(
	mediaType: VersionMediaType,
	mediaId: number,
	versions: PlaybackVersion[] | undefined,
): VersionChoiceState {
	const queryClient = useQueryClient();
	const listed = versions ?? [];
	const enabled = listed.length > 1;
	const queryKey = [PLAYBACK_VERSIONS_QUERY_KEY, mediaType, mediaId];
	const query = useQuery({
		queryKey,
		queryFn: async () =>
			getPlaybackVersions(mediaType, mediaId, await detectCapabilities()),
		enabled,
		staleTime: 60_000,
	});
	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: (fileId: number | null) =>
			saveVersionChoice(mediaType, mediaId, fileId),
		onSuccess: () => {
			void queryClient.invalidateQueries({
				queryKey: [PLAYBACK_VERSIONS_QUERY_KEY],
			});
		},
	});
	const pending = save.isPending ? save.variables : undefined;
	const data = query.data;
	const fileId = !enabled
		? undefined
		: typeof pending === "number"
			? pending
			: (data?.rememberedFileId ?? data?.defaultFileId);
	return {
		versions: listed,
		fileId,
		remembered: pending === undefined ? !!data?.rememberedFileId : true,
		choose: (next) => save.mutate(next),
		saving: save.isPending,
		error: save.isError
			? apiErrorMessage(save.error, "The version could not be saved.")
			: null,
	};
}

function versionOptions(choice: VersionChoiceState): SelectOption<number>[] {
	const options: SelectOption<number>[] = choice.versions.map((version) => ({
		value: version.fileId,
		label: version.label,
		description: version.recorded ? "Library file" : undefined,
	}));
	if (choice.remembered)
		options.push({
			value: AUTOMATIC,
			label: "Choose automatically",
			description: AUTOMATIC_DESCRIPTION,
			icon: Sparkles,
		});
	return options;
}

// The version dropdown of a movie's detail page. Hidden unless the movie has several versions.
export function VersionDropdown({
	choice,
	className,
}: {
	choice: VersionChoiceState;
	className: string;
}) {
	if (choice.versions.length < 2) return null;
	return (
		<span className="inline-flex flex-col gap-1 min-w-0">
			<SelectDropdown<number>
				value={choice.fileId ?? choice.versions[0].fileId}
				options={versionOptions(choice)}
				onChange={(value) =>
					choice.choose(value === AUTOMATIC ? null : value)
				}
				disabled={choice.saving}
				ariaLabel="Version"
				className={className}
				menuWidth={360}
			/>
			{choice.error && (
				<span className="text-sm text-destructive" role="alert">
					{choice.error}
				</span>
			)}
		</span>
	);
}

// The version list of one episode, opened from its More menu. Picking a version remembers it for
// the show, and Play starts the episode on the picked version.
export function EpisodeVersionDialog({
	mediaType,
	episodeId,
	versions,
	title,
	onClose,
}: {
	mediaType: "episode" | "anime_episode";
	episodeId: number;
	versions: PlaybackVersion[];
	title: string;
	onClose: () => void;
}) {
	const choice = useVersionChoice(mediaType, episodeId, versions);
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });
	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Version"
				className="bg-background rounded-lg w-full max-w-md border border-border shadow-2xl p-6 space-y-4 overflow-y-auto"
				style={{ maxHeight: "90vh" }}
			>
				<div className="flex items-start gap-3">
					<Layers className="w-6 h-6 text-primary shrink-0" />
					<div className="flex-1 min-w-0">
						<h2 className="text-xl font-bold">Version</h2>
						<p className="text-sm text-muted-foreground truncate">
							{title}
						</p>
					</div>
					<button
						type="button"
						onClick={onClose}
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<p className="text-sm text-muted-foreground">
					The picked version is remembered for every episode of this
					show that has one like it.
				</p>
				<div
					role="radiogroup"
					aria-label="Versions"
					className="space-y-1"
				>
					{versionOptions(choice).map((option) => {
						const selected =
							option.value === AUTOMATIC
								? false
								: option.value === choice.fileId;
						return (
							<button
								key={option.value}
								type="button"
								role="radio"
								aria-checked={selected}
								disabled={choice.saving}
								onClick={() =>
									choice.choose(
										option.value === AUTOMATIC
											? null
											: option.value,
									)
								}
								className="watch-focus w-full flex items-start gap-3 px-3 py-2 rounded-lg text-left hover:bg-muted transition cursor-pointer disabled:opacity-50"
							>
								<span className="flex-1 min-w-0">
									<span className="block text-sm">
										{option.label}
									</span>
									{option.description && (
										<span className="block text-xs text-muted-foreground">
											{option.description}
										</span>
									)}
								</span>
								{selected && (
									<Check className="w-4 h-4 text-primary mt-0.5 shrink-0" />
								)}
							</button>
						);
					})}
				</div>
				{choice.error && (
					<p className="text-sm text-destructive" role="alert">
						{choice.error}
					</p>
				)}
				<div className="flex justify-end">
					<Link
						href={playHref(
							mediaType,
							episodeId,
							undefined,
							choice.fileId,
						)}
						className="flex items-center gap-2 px-5 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 cursor-pointer transition font-medium"
					>
						{choice.saving ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<Play className="w-4 h-4" />
						)}
						Play this version
					</Link>
				</div>
			</div>
		</div>
	);
}
