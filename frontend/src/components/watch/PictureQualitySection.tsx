"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Eye, Loader2 } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import {
	fetchHdrFiles,
	fetchHdrPreview,
	fetchQualityOptions,
	HDR_FILES_QUERY_KEY,
	QUALITY_OPTIONS_QUERY_KEY,
	type QualityChoice,
} from "@/lib/api/playbackQuality";
import type { HdrMode, QualityLevel } from "@/lib/api/watch";
import { formatTimecode } from "@/lib/playback/time";

export interface PictureSettings {
	hdrMode: HdrMode;
	toneMapping: string;
	maxQuality: QualityLevel;
	remoteMaxQuality: QualityLevel;
}

export const DEFAULT_PICTURE_SETTINGS: PictureSettings = {
	hdrMode: "auto",
	toneMapping: "auto",
	maxQuality: "original",
	remoteMaxQuality: "original",
};

// Points in a file a preview frame can come from, as shares of its length.
const PREVIEW_POINTS = [0.1, 0.25, 0.5, 0.75];

const FALLBACK_HDR_MODES: QualityChoice[] = [
	{ value: "auto", label: "Automatic" },
	{ value: "alwaysSdr", label: "Always standard dynamic range" },
	{ value: "preferHdr", label: "Prefer HDR" },
];
const FALLBACK_LEVELS: QualityChoice[] = [
	{ value: "original", label: "Original" },
	{ value: "2160", label: "4K" },
	{ value: "1440", label: "1440p" },
	{ value: "1080", label: "1080p" },
	{ value: "720", label: "720p" },
	{ value: "480", label: "480p" },
];

function toOptions<T extends string>(
	choices: QualityChoice[],
): SelectOption<T>[] {
	return choices.map((choice) => ({
		value: choice.value as T,
		label: choice.label,
		description: choice.description ?? undefined,
	}));
}

function Field({
	label,
	hint,
	children,
}: {
	label: string;
	hint?: string;
	children: React.ReactNode;
}) {
	return (
		<div className="space-y-2">
			<p className="font-medium">{label}</p>
			{children}
			{hint && <p className="text-sm text-muted-foreground">{hint}</p>}
		</div>
	);
}

// HDR mode, tone mapping curve and quality caps of a profile, with a tone mapping preview.
export default function PictureQualitySection({
	settings,
	onChange,
	dropdownClass,
}: {
	settings: PictureSettings;
	onChange: (settings: PictureSettings) => void;
	dropdownClass: string;
}) {
	const { data: options } = useQuery({
		queryKey: QUALITY_OPTIONS_QUERY_KEY,
		queryFn: fetchQualityOptions,
		staleTime: 60_000,
	});
	const { data: files } = useQuery({
		queryKey: HDR_FILES_QUERY_KEY,
		queryFn: fetchHdrFiles,
		staleTime: 60_000,
	});
	const [fileId, setFileId] = useState<number | null>(null);
	const [point, setPoint] = useState(PREVIEW_POINTS[1]);
	const [preview, setPreview] = useState<string | null>(null);
	const [previewError, setPreviewError] = useState<string | null>(null);
	const [loadingPreview, setLoadingPreview] = useState(false);

	useEffect(
		() => () => {
			if (preview) URL.revokeObjectURL(preview);
		},
		[preview],
	);

	const set = (changes: Partial<PictureSettings>) =>
		onChange({ ...settings, ...changes });

	const levels = toOptions<QualityLevel>(
		options?.qualityLevels ?? FALLBACK_LEVELS,
	);
	const toneMappings = toOptions<string>(
		options?.toneMappings ?? [{ value: "auto", label: "Automatic" }],
	);
	// A saved curve this server's tone mapper lacks still shows, so it can be changed.
	if (!toneMappings.some((option) => option.value === settings.toneMapping)) {
		toneMappings.push({
			value: settings.toneMapping,
			label: settings.toneMapping,
			description: "Not offered on this server, so its default is used",
		});
	}

	const chosenFile =
		files?.find((file) => file.fileId === fileId) ?? files?.[0] ?? null;
	const fileOptions: SelectOption<number>[] = (files ?? []).map((file) => ({
		value: file.fileId,
		label: file.title,
		description: [
			file.hdrType === "DV" && file.dolbyVisionProfile
				? `Dolby Vision profile ${file.dolbyVisionProfile}`
				: file.hdrType,
			file.fileName,
		]
			.filter(Boolean)
			.join(" · "),
	}));
	const duration = chosenFile?.duration ?? 0;
	const pointOptions: SelectOption<number>[] = PREVIEW_POINTS.map(
		(share) => ({
			value: share,
			label: duration
				? formatTimecode(duration * share)
				: `${share * 100}%`,
		}),
	);

	const showPreview = async () => {
		if (!chosenFile) return;
		setLoadingPreview(true);
		setPreviewError(null);
		try {
			const image = await fetchHdrPreview(
				chosenFile.fileId,
				duration * point,
				settings.toneMapping,
			);
			setPreview(URL.createObjectURL(image));
		} catch (error) {
			setPreview(null);
			setPreviewError(
				apiErrorMessage(error, "The preview could not be rendered."),
			);
		} finally {
			setLoadingPreview(false);
		}
	};

	return (
		<section className="space-y-5 p-5 rounded-xl border border-border bg-card">
			<p className="font-medium">Picture</p>
			<Field label="HDR">
				<SelectDropdown<HdrMode>
					value={settings.hdrMode}
					options={toOptions<HdrMode>(
						options?.hdrModes ?? FALLBACK_HDR_MODES,
					)}
					onChange={(hdrMode) => set({ hdrMode })}
					ariaLabel="HDR"
					className={dropdownClass}
				/>
			</Field>
			<Field
				label="Tone mapping"
				hint="The curve that fits HDR brightness into a standard screen when the video is converted."
			>
				<SelectDropdown<string>
					value={settings.toneMapping}
					options={toneMappings}
					onChange={(toneMapping) => set({ toneMapping })}
					ariaLabel="Tone mapping"
					className={dropdownClass}
				/>
			</Field>
			<div className="grid gap-4 sm:grid-cols-2">
				<Field label="Highest quality at home">
					<SelectDropdown<QualityLevel>
						value={settings.maxQuality}
						options={levels}
						onChange={(maxQuality) => set({ maxQuality })}
						ariaLabel="Highest quality at home"
						className={dropdownClass}
					/>
				</Field>
				<Field label="Highest quality away from home">
					<SelectDropdown<QualityLevel>
						value={settings.remoteMaxQuality}
						options={levels}
						onChange={(remoteMaxQuality) =>
							set({ remoteMaxQuality })
						}
						ariaLabel="Highest quality away from home"
						className={dropdownClass}
					/>
				</Field>
			</div>
			<p className="text-sm text-muted-foreground">
				Videos above a limit are converted down to it. Smaller videos
				play as they are.
			</p>
			{files && files.length > 0 && (
				<div className="space-y-3">
					<p className="font-medium">Tone mapping preview</p>
					<div className="grid gap-4 sm:grid-cols-2">
						<SelectDropdown<number>
							value={chosenFile?.fileId ?? files[0].fileId}
							options={fileOptions}
							onChange={setFileId}
							ariaLabel="Preview video"
							className={dropdownClass}
						/>
						<SelectDropdown<number>
							value={point}
							options={pointOptions}
							onChange={setPoint}
							ariaLabel="Preview frame"
							className={dropdownClass}
						/>
					</div>
					<button
						type="button"
						onClick={() => void showPreview()}
						disabled={loadingPreview}
						className="watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-muted font-semibold hover:bg-accent transition cursor-pointer disabled:opacity-50"
					>
						{loadingPreview ? (
							<Loader2 className="w-5 h-5 animate-spin" />
						) : (
							<Eye className="w-5 h-5" />
						)}
						Show preview
					</button>
					{previewError && (
						<p className="text-destructive" role="alert">
							{previewError}
						</p>
					)}
					{preview && (
						<div className="space-y-2">
							<div className="grid grid-cols-2 gap-4 text-sm text-muted-foreground">
								<p>Without tone mapping</p>
								<p>With this setting</p>
							</div>
							{/* eslint-disable-next-line @next/next/no-img-element --
                               A blob URL of a rendered frame, which the image optimizer can't fetch. */}
							<img
								src={preview}
								alt="The frame without tone mapping beside the same frame with the chosen tone mapping"
								className="w-full rounded-lg"
							/>
						</div>
					)}
				</div>
			)}
		</section>
	);
}
