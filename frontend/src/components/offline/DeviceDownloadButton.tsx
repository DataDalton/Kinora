"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { HardDriveDownload, Loader2, X } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { useToast } from "@/components/toast/ToastProvider";
import { usePermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	DOWNLOAD_PERMISSION,
	getDownloadOptions,
	type DownloadQuality,
	type DownloadTarget,
	type QualityChoice,
} from "@/lib/api/offline";
import { formatBytes } from "@/lib/format";
import { detectCapabilities } from "@/lib/playback/capabilities";
import { startDeviceDownload } from "@/lib/offline/manager";
import { isFileSystemSupported } from "@/lib/offline/storage";

const SCOPE_PERMISSIONS: Record<string, string> = {
	movie: "movies.play",
	episode: "shows.play",
	anime_episode: "anime.play",
	track: "music.play",
	show: "shows.play",
	anime: "anime.play",
};

// Choices for a season or album, where each item gets its own size estimate on the server.
const GROUP_VIDEO_CHOICES: QualityChoice[] = [
	{
		quality: "original",
		label: "Original",
		converted: false,
		available: true,
		reason: "Files this device can't play as stored are converted to 1080p.",
		height: null,
		estimatedBytes: null,
	},
	...(["1080p", "720p", "saver"] as const).map((quality) => ({
		quality,
		label: quality === "saver" ? "Data saver" : quality,
		converted: true,
		available: true,
		reason: null,
		height: null,
		estimatedBytes: null,
	})),
];
const GROUP_MUSIC_CHOICES: QualityChoice[] = [
	{
		quality: "original",
		label: "Original",
		converted: false,
		available: true,
		reason: "Tracks this device can't play as stored are converted to AAC.",
		height: null,
		estimatedBytes: null,
	},
	{
		quality: "audio",
		label: "AAC",
		converted: true,
		available: true,
		reason: null,
		height: null,
		estimatedBytes: null,
	},
];

function scopeOf(target: DownloadTarget): string {
	if (target.kind === "item") return target.mediaType;
	if (target.kind === "season") return target.showType;
	return "track";
}

function choiceLabel(choice: QualityChoice): string {
	const size = choice.estimatedBytes
		? `, about ${formatBytes(choice.estimatedBytes)}`
		: "";
	return `${choice.label}${size}`;
}

export function DownloadDialog({
	target,
	title,
	onClose,
}: {
	target: DownloadTarget;
	title: string;
	onClose: () => void;
}) {
	const toast = useToast();
	const [choices, setChoices] = useState<QualityChoice[] | null>(
		target.kind === "item"
			? null
			: target.kind === "album"
				? GROUP_MUSIC_CHOICES
				: GROUP_VIDEO_CHOICES,
	);
	const [quality, setQuality] = useState<DownloadQuality>("original");
	const [error, setError] = useState<string | null>(null);
	const [saving, setSaving] = useState(false);
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		disabled: saving,
	});

	const itemMediaType = target.kind === "item" ? target.mediaType : null;
	const itemMediaId = target.kind === "item" ? target.mediaId : null;
	useEffect(() => {
		if (itemMediaType === null || itemMediaId === null) return;
		let cancelled = false;
		detectCapabilities()
			.then((capabilities) =>
				getDownloadOptions(itemMediaType, itemMediaId, capabilities),
			)
			.then((options) => {
				if (cancelled) return;
				setChoices(options.qualities);
				setQuality(options.defaultQuality);
			})
			.catch((failure: Error) => {
				if (!cancelled) setError(failure.message);
			});
		return () => {
			cancelled = true;
		};
	}, [itemMediaType, itemMediaId]);

	const available = (choices ?? []).filter((choice) => choice.available);
	const chosen = choices?.find((choice) => choice.quality === quality);
	const unavailableOriginal = choices?.find(
		(choice) => choice.quality === "original" && !choice.available,
	);

	const start = async () => {
		setSaving(true);
		setError(null);
		try {
			const result = await startDeviceDownload(target, quality);
			const count = result.downloads.length;
			toast.success(
				count === 1 ? "Download started" : `${count} downloads started`,
				{
					description:
						result.skipped.length > 0
							? `${result.skipped.length} could not be downloaded. ${result.skipped[0].reason}`
							: "The server prepares the file, then this device saves it. Follow it on the downloads page.",
				},
			);
			onClose();
		} catch (failure) {
			setError((failure as Error).message);
			setSaving(false);
		}
	};

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Download to this device"
				className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6 space-y-4 max-h-[90vh] overflow-y-auto"
			>
				<div className="flex items-start gap-3">
					<HardDriveDownload className="w-6 h-6 text-primary shrink-0" />
					<div className="flex-1 min-w-0">
						<h2 className="text-xl font-bold">
							Download to this device
						</h2>
						<p className="text-sm text-muted-foreground truncate">
							{title}
						</p>
					</div>
					<button
						onClick={onClose}
						disabled={saving}
						className="p-1.5 rounded text-muted-foreground hover:bg-muted transition cursor-pointer"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				{!isFileSystemSupported() && (
					<p className="text-sm text-destructive">
						This browser can't keep files for offline viewing.
					</p>
				)}
				{choices === null && !error && (
					<p className="flex items-center gap-2 text-sm text-muted-foreground">
						<Loader2 className="w-4 h-4 animate-spin" />
						Checking what this device plays
					</p>
				)}
				{choices !== null && (
					<div className="space-y-2">
						<label
							className="text-sm font-medium"
							htmlFor="download-quality"
						>
							Quality
						</label>
						<SelectDropdown
							id="download-quality"
							value={quality}
							options={available.map((choice) => ({
								value: choice.quality,
								label: choiceLabel(choice),
								description: choice.reason ?? undefined,
							}))}
							onChange={setQuality}
							ariaLabel="Quality"
						/>
						{chosen?.converted && (
							<p className="text-xs text-muted-foreground">
								The server converts the file first, which takes
								a while and waits while others are watching.
							</p>
						)}
						{unavailableOriginal?.reason && (
							<p className="text-xs text-muted-foreground">
								Original is not offered.{" "}
								{unavailableOriginal.reason}
							</p>
						)}
					</div>
				)}
				{error && <p className="text-sm text-destructive">{error}</p>}
				<div className="flex gap-3 justify-between items-center pt-2">
					<Link
						href="/offline"
						className="text-sm text-primary hover:underline"
					>
						Downloads on this device
					</Link>
					<button
						onClick={start}
						disabled={
							saving ||
							choices === null ||
							available.length === 0 ||
							!isFileSystemSupported()
						}
						className="flex items-center gap-2 px-6 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 cursor-pointer transition disabled:opacity-50 disabled:cursor-not-allowed"
					>
						{saving ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<HardDriveDownload className="w-4 h-4" />
						)}
						Download
					</button>
				</div>
			</div>
		</div>
	);
}

// Opens the download dialog for an item, a season or an album. Hidden for accounts that
// can't download to devices or play the library.
export default function DeviceDownloadButton({
	target,
	title,
	variant = "full",
}: {
	target: DownloadTarget;
	title: string;
	variant?: "full" | "icon";
}) {
	const { hasPermission, loading } = usePermissions();
	const [open, setOpen] = useState(false);
	if (
		loading ||
		!hasPermission(DOWNLOAD_PERMISSION) ||
		!hasPermission(SCOPE_PERMISSIONS[scopeOf(target)] ?? "system.admin")
	)
		return null;

	return (
		<>
			{variant === "icon" ? (
				<button
					onClick={(event) => {
						event.stopPropagation();
						setOpen(true);
					}}
					className="p-1.5 rounded text-muted-foreground hover:bg-muted transition cursor-pointer"
					title="Download to this device"
					aria-label={`Download ${title} to this device`}
				>
					<HardDriveDownload className="w-4 h-4" />
				</button>
			) : (
				<button
					onClick={() => setOpen(true)}
					className="w-full flex items-center justify-center gap-2 px-4 py-2.5 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
				>
					<HardDriveDownload className="w-4 h-4" />
					Download to this device
				</button>
			)}
			{open && (
				<DownloadDialog
					target={target}
					title={title}
					onClose={() => setOpen(false)}
				/>
			)}
		</>
	);
}
