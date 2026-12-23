"use client";

import {
	useEffect,
	useRef,
	useState,
	type FormEvent,
	type KeyboardEvent as ReactKeyboardEvent,
	type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AudioLines,
	Check,
	Clapperboard,
	Eye,
	EyeOff,
	FileVideo,
	FolderPlus,
	HardDriveDownload,
	Info,
	Layers,
	Library,
	Loader2,
	MoreHorizontal,
	Plus,
	RotateCcw,
	ScanSearch,
	Trash2,
	X,
	type LucideIcon,
} from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { AnalysisDialog } from "@/components/MediaAnalysisButton";
import { DownloadDialog } from "@/components/offline/DeviceDownloadButton";
import { playHref } from "@/components/player/PlayButtons";
import { useToast } from "@/components/toast/ToastProvider";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import { formatBytes } from "@/lib/format";
import {
	analyzeItemNow,
	type AnalyzedMediaType,
} from "@/lib/api/mediaAnalysis";
import type { DownloadTarget } from "@/lib/api/offline";
import {
	getShowPreferences,
	saveShowPreferences,
	setSeriesWatched,
	setWatched,
	SHOW_PREFERENCES_QUERY_KEY,
	type PlaybackMediaType,
	type SeriesMark,
	type ShowPreferenceKind,
	type ShowPreferences,
	type ShowSubtitleChoice,
	type ShowType,
} from "@/lib/api/playback";
import {
	addToCollection,
	createCollection,
	deleteLibraryTitle,
	getMediaInfo,
	getWatchCollections,
	removeFromCollection,
	WATCH_QUERY_KEY,
	type MediaInfoFile,
	type MediaInfoType,
	type WatchDetail,
	type WatchEpisode,
	type WatchSeason,
} from "@/lib/api/watch";
import { refreshWatchState } from "@/lib/api/watchState";
import { languageName } from "@/lib/playback/labels";
import { formatTimecode } from "@/lib/playback/time";
import { EpisodeVersionDialog } from "./VersionPicker";
import { withCleanup } from "@/lib/withCleanup";

const MENU_WIDTH = 260;
const MENU_ITEM_CLASS =
	"w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm text-left hover:bg-accent focus:bg-accent focus:outline-none transition cursor-pointer disabled:opacity-50";
const DIALOG_BACKDROP =
	"fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4";
const PRIMARY_BUTTON =
	"flex items-center gap-2 px-5 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 cursor-pointer transition font-medium disabled:opacity-50 disabled:cursor-not-allowed";
const PLAIN_BUTTON =
	"flex items-center gap-2 px-5 py-2 rounded-lg bg-muted hover:bg-accent cursor-pointer transition font-medium disabled:opacity-50";
const DANGER_BUTTON =
	"flex items-center gap-2 px-5 py-2 rounded-lg bg-destructive text-destructive-foreground hover:opacity-90 cursor-pointer transition font-medium disabled:opacity-50";
const DROPDOWN_CLASS =
	"watch-focus w-full flex items-center justify-between gap-2 px-4 py-2.5 rounded-lg bg-muted border border-border text-left cursor-pointer font-medium";

export interface MenuEntry {
	key: string;
	label: string;
	icon: LucideIcon;
	onSelect?: () => void;
	href?: string;
	danger?: boolean;
	disabled?: boolean;
}

// A More button and its menu. Arrow keys move between entries, Escape and a click outside close it.
export function WatchMenu({
	label,
	entries,
	buttonClassName,
	iconClassName = "w-5 h-5",
}: {
	label: string;
	entries: MenuEntry[];
	buttonClassName: string;
	iconClassName?: string;
}) {
	const [open, setOpen] = useState(false);
	const [anchor, setAnchor] = useState<DOMRect | null>(null);
	const buttonRef = useRef<HTMLButtonElement>(null);
	const menuRef = useRef<HTMLDivElement>(null);
	useModalDismiss({ isOpen: open, onClose: () => setOpen(false) });

	useEffect(() => {
		if (!open) return;
		const onMouseDown = (event: MouseEvent) => {
			const target = event.target as Node;
			if (
				menuRef.current?.contains(target) ||
				buttonRef.current?.contains(target)
			)
				return;
			setOpen(false);
		};
		document.addEventListener("mousedown", onMouseDown);
		menuRef.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
		return () => document.removeEventListener("mousedown", onMouseDown);
	}, [open]);

	if (entries.length === 0) return null;

	const onMenuKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
		if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
		event.preventDefault();
		const items = Array.from(
			menuRef.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ??
				[],
		);
		const at = items.indexOf(document.activeElement as HTMLElement);
		const step = event.key === "ArrowDown" ? 1 : -1;
		items[(at + step + items.length) % items.length]?.focus();
	};

	const position = (() => {
		if (!anchor || typeof window === "undefined") return {};
		const left = Math.max(
			8,
			Math.min(anchor.left, window.innerWidth - MENU_WIDTH - 8),
		);
		const below = window.innerHeight - anchor.bottom;
		return below > entries.length * 40 + 24
			? { top: anchor.bottom + 6, left }
			: { bottom: window.innerHeight - anchor.top + 6, left };
	})();

	const select = (entry: MenuEntry) => {
		setOpen(false);
		entry.onSelect?.();
	};

	return (
		<>
			<button
				ref={buttonRef}
				type="button"
				onClick={() => {
					setAnchor(
						buttonRef.current?.getBoundingClientRect() ?? null,
					);
					setOpen((value) => !value);
				}}
				aria-haspopup="menu"
				aria-expanded={open}
				aria-label={label}
				title="More"
				className={buttonClassName}
			>
				<MoreHorizontal className={iconClassName} />
			</button>
			{open &&
				typeof document !== "undefined" &&
				createPortal(
					<div
						ref={menuRef}
						role="menu"
						aria-label={label}
						onKeyDown={onMenuKey}
						className="fixed z-[70] p-1 rounded-xl border border-border bg-card text-card-foreground shadow-2xl"
						style={{ width: MENU_WIDTH, ...position }}
					>
						{entries.map((entry) => {
							const Icon = entry.icon;
							const content = (
								<>
									<Icon
										className={`w-4 h-4 shrink-0 ${entry.danger ? "text-destructive" : "text-muted-foreground"}`}
									/>
									<span
										className={
											entry.danger
												? "text-destructive"
												: undefined
										}
									>
										{entry.label}
									</span>
								</>
							);
							return entry.href ? (
								<Link
									key={entry.key}
									role="menuitem"
									href={entry.href}
									className={MENU_ITEM_CLASS}
									onClick={() => setOpen(false)}
								>
									{content}
								</Link>
							) : (
								<button
									key={entry.key}
									role="menuitem"
									type="button"
									disabled={entry.disabled}
									className={MENU_ITEM_CLASS}
									onClick={() => select(entry)}
								>
									{content}
								</button>
							);
						})}
					</div>,
					document.body,
				)}
		</>
	);
}

// The frame of the menu's dialogs, a title row with an icon and a close button over the content.
function WatchDialog({
	title,
	subtitle,
	icon: Icon,
	onClose,
	busy = false,
	wide = false,
	children,
}: {
	title: string;
	subtitle?: string;
	icon: LucideIcon;
	onClose: () => void;
	busy?: boolean;
	wide?: boolean;
	children: ReactNode;
}) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		disabled: busy,
	});
	return (
		<div className={DIALOG_BACKDROP} {...backdrop}>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={title}
				className={`bg-background rounded-lg w-full border border-border shadow-2xl p-6 space-y-4 overflow-y-auto ${wide ? "max-w-2xl" : "max-w-md"}`}
				style={{ maxHeight: "90vh" }}
			>
				<div className="flex items-start gap-3">
					<Icon className="w-6 h-6 text-primary shrink-0" />
					<div className="flex-1 min-w-0">
						<h2 className="text-xl font-bold">{title}</h2>
						{subtitle && (
							<p className="text-sm text-muted-foreground truncate">
								{subtitle}
							</p>
						)}
					</div>
					<button
						type="button"
						onClick={onClose}
						disabled={busy}
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				{children}
			</div>
		</div>
	);
}

// Media info

function formatBitrate(bitsPerSecond: number | null): string | null {
	if (!bitsPerSecond || bitsPerSecond <= 0) return null;
	if (bitsPerSecond >= 1_000_000)
		return `${(bitsPerSecond / 1_000_000).toFixed(1)} Mbps`;
	return `${Math.round(bitsPerSecond / 1000)} kbps`;
}

function trackLanguage(language: string | null): string {
	return languageName(language) ?? language ?? "Unknown language";
}

function audioLine(track: MediaInfoFile["audioTracks"][number]): string {
	return [
		trackLanguage(track.language),
		track.title && track.title !== trackLanguage(track.language)
			? track.title
			: null,
		[track.codec, track.channelLayout].filter(Boolean).join(" "),
		track.profile,
		formatBitrate(track.bitrate),
		track.default ? "default" : null,
	]
		.filter(Boolean)
		.join(", ");
}

function subtitleLine(track: MediaInfoFile["subtitleTracks"][number]): string {
	return [
		trackLanguage(track.language),
		track.title && track.title !== trackLanguage(track.language)
			? track.title
			: null,
		track.codec,
		track.forced ? "forced" : null,
		track.hearingImpaired ? "SDH" : null,
		track.external ? "separate file" : null,
		track.default ? "default" : null,
	]
		.filter(Boolean)
		.join(", ");
}

function InfoRows({ rows }: { rows: [string, string | null][] }) {
	const shown = rows.filter((row): row is [string, string] => !!row[1]);
	return (
		<dl
			className="grid gap-x-4 gap-y-1 text-sm"
			style={{ gridTemplateColumns: "auto 1fr" }}
		>
			{shown.map(([key, value]) => (
				<div key={key} className="contents">
					<dt className="text-muted-foreground">{key}</dt>
					<dd className="break-all">{value}</dd>
				</div>
			))}
		</dl>
	);
}

function MediaInfoFileView({
	file,
	label,
}: {
	file: MediaInfoFile;
	label: string | null;
}) {
	const video = file.video;
	return (
		<section className="p-4 rounded-lg border border-border space-y-3">
			<div className="space-y-1">
				{label && (
					<p className="text-xs font-semibold text-primary">
						{label}
					</p>
				)}
				<p className="font-semibold break-all">
					{file.fileName ?? "File"}
				</p>
				{file.badges.length > 0 && (
					<div className="flex flex-wrap gap-1.5">
						{file.badges.map((badge) => (
							<span
								key={badge}
								className="px-2 py-0.5 rounded-md border border-border text-xs font-semibold"
							>
								{badge}
							</span>
						))}
					</div>
				)}
			</div>
			<InfoRows
				rows={[
					["Path", file.path],
					["Container", file.container],
					["Size", file.size ? formatBytes(file.size) : null],
					[
						"Length",
						file.duration ? formatTimecode(file.duration) : null,
					],
					["Bitrate", formatBitrate(file.bitrate)],
					[
						"Video codec",
						video
							? [video.codec, video.profile]
									.filter(Boolean)
									.join(" ") || null
							: null,
					],
					[
						"Resolution",
						video?.width && video.height
							? `${video.width} x ${video.height}${video.resolution ? ` (${video.resolution})` : ""}`
							: (video?.resolution ?? null),
					],
					[
						"HDR format",
						video
							? video.hdr
								? `${video.hdr}${video.dolbyVisionProfile ? `, profile ${video.dolbyVisionProfile}` : ""}`
								: "SDR"
							: null,
					],
					[
						"Bit depth",
						video?.bitDepth ? `${video.bitDepth} bit` : null,
					],
					[
						"Frame rate",
						video?.frameRate ? `${video.frameRate} fps` : null,
					],
				]}
			/>
			<div className="space-y-1">
				<p className="text-sm font-semibold">
					Audio tracks ({file.audioTracks.length})
				</p>
				{file.audioTracks.length === 0 ? (
					<p className="text-sm text-muted-foreground">None</p>
				) : (
					<ul className="space-y-1 text-sm">
						{file.audioTracks.map((track) => (
							<li key={track.index}>{audioLine(track)}</li>
						))}
					</ul>
				)}
			</div>
			<div className="space-y-1">
				<p className="text-sm font-semibold">
					Subtitle tracks ({file.subtitleTracks.length})
				</p>
				{file.subtitleTracks.length === 0 ? (
					<p className="text-sm text-muted-foreground">None</p>
				) : (
					<ul className="space-y-1 text-sm">
						{file.subtitleTracks.map((track) => (
							<li key={`${track.index}-${track.title ?? ""}`}>
								{subtitleLine(track)}
							</li>
						))}
					</ul>
				)}
			</div>
		</section>
	);
}

// Every version of a movie or episode with its container, size, video format and tracks.
export function MediaInfoDialog({
	mediaType,
	id,
	title,
	onClose,
}: {
	mediaType: MediaInfoType;
	id: number;
	title: string;
	onClose: () => void;
}) {
	const { data, isPending, isError, error } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "media-info", mediaType, id],
		queryFn: () => getMediaInfo(mediaType, id),
		staleTime: 60_000,
	});
	const several = (data?.files.length ?? 0) > 1;
	return (
		<WatchDialog
			title="Media info"
			subtitle={title}
			icon={FileVideo}
			onClose={onClose}
			wide
		>
			{isPending ? (
				<div className="flex justify-center py-6">
					<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
				</div>
			) : isError ? (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(error, "The media info could not load.")}
				</p>
			) : data.files.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					There is no file for this title yet.
				</p>
			) : (
				<div className="space-y-3">
					{data.files.map((file, index) => (
						<MediaInfoFileView
							key={file.fileId ?? file.fileName ?? index}
							file={file}
							label={
								several
									? index === 0
										? "Main version"
										: `Version ${index + 1}`
									: null
							}
						/>
					))}
				</div>
			)}
		</WatchDialog>
	);
}

// Audio and subtitles

const PROFILE_CHOICE = "profile";
const SUBTITLES_OFF = "off";

function subtitleKey(choice: {
	language?: string | null;
	forced?: boolean;
	hearingImpaired?: boolean;
}): string {
	return `${languageName(choice.language) ?? choice.language ?? ""}|${choice.forced ? 1 : 0}|${choice.hearingImpaired ? 1 : 0}`;
}

function storedAudio(preferences: ShowPreferences | undefined): string {
	return preferences?.audioLanguage
		? (languageName(preferences.audioLanguage) ?? preferences.audioLanguage)
		: PROFILE_CHOICE;
}

function storedSubtitle(preferences: ShowPreferences | undefined): string {
	const subtitle = preferences?.subtitle;
	if (!subtitle) return PROFILE_CHOICE;
	if (!subtitle.enabled) return SUBTITLES_OFF;
	return subtitleKey(subtitle);
}

/**
 * The audio language and subtitle this profile plays a movie, or every episode of a show, with.
 * The choices are stored the way the player remembers a pick, so the player and this dialog
 * change the same setting. Tracks come from the file of fileType and fileId.
 */
export function TrackChoicesDialog({
	kind,
	ownerId,
	fileType,
	fileId,
	title,
	onClose,
}: {
	kind: ShowPreferenceKind;
	ownerId: number;
	fileType: MediaInfoType;
	fileId: number;
	title: string;
	onClose: () => void;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const preferenceKey = [SHOW_PREFERENCES_QUERY_KEY, kind, ownerId];
	const preferences = useQuery({
		queryKey: preferenceKey,
		queryFn: () => getShowPreferences(kind, ownerId),
		staleTime: 30_000,
	});
	const info = useQuery({
		queryKey: [WATCH_QUERY_KEY, "media-info", fileType, fileId],
		queryFn: () => getMediaInfo(fileType, fileId),
		staleTime: 60_000,
	});
	const [audio, setAudio] = useState<string | null>(null);
	const [subtitle, setSubtitle] = useState<string | null>(null);

	const file = info.data?.files[0];
	const audioByName = new Map<string, string | null>();
	for (const track of file?.audioTracks ?? []) {
		const name = trackLanguage(track.language);
		if (!audioByName.has(name)) audioByName.set(name, track.language);
	}
	const subtitleChoices = new Map<string, ShowSubtitleChoice>();
	const subtitleLabels = new Map<string, string>();
	for (const track of file?.subtitleTracks ?? []) {
		const key = subtitleKey(track);
		if (subtitleChoices.has(key)) continue;
		subtitleChoices.set(key, {
			enabled: true,
			language: track.language,
			forced: track.forced,
			hearingImpaired: track.hearingImpaired,
		});
		subtitleLabels.set(
			key,
			[
				trackLanguage(track.language),
				track.forced ? "forced" : null,
				track.hearingImpaired ? "SDH" : null,
			]
				.filter(Boolean)
				.join(", "),
		);
	}
	const audioValue = audio ?? storedAudio(preferences.data);
	const subtitleValue = subtitle ?? storedSubtitle(preferences.data);

	const save = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			saveShowPreferences(kind, ownerId, {
				audioLanguage:
					audioValue === PROFILE_CHOICE
						? null
						: (audioByName.get(audioValue) ?? audioValue),
				subtitle:
					subtitleValue === PROFILE_CHOICE
						? null
						: subtitleValue === SUBTITLES_OFF
							? { enabled: false }
							: (subtitleChoices.get(subtitleValue) ?? null),
			}),
		onSuccess: (stored) => {
			queryClient.setQueryData(preferenceKey, stored);
			void queryClient.invalidateQueries({
				queryKey: [SHOW_PREFERENCES_QUERY_KEY],
			});
			toast.success("Audio and subtitles saved", {
				description: "The player starts with these tracks.",
			});
			onClose();
		},
	});

	const loading = preferences.isPending || info.isPending;
	const failed = preferences.error ?? info.error;
	const audioOptions = [
		{ value: PROFILE_CHOICE, label: "Profile default" },
		...Array.from(audioByName.keys()).map((name) => ({
			value: name,
			label: name,
		})),
	];
	// A stored language the file lacks still shows, so the choice is not lost silently.
	if (!audioOptions.some((option) => option.value === audioValue))
		audioOptions.push({ value: audioValue, label: audioValue });
	const subtitleOptions = [
		{ value: PROFILE_CHOICE, label: "Profile default" },
		{ value: SUBTITLES_OFF, label: "Off" },
		...Array.from(subtitleLabels.entries()).map(([value, label]) => ({
			value,
			label,
		})),
	];
	if (!subtitleOptions.some((option) => option.value === subtitleValue)) {
		const stored = preferences.data?.subtitle;
		subtitleOptions.push({
			value: subtitleValue,
			label: stored ? trackLanguage(stored.language ?? null) : "Stored",
		});
	}

	return (
		<WatchDialog
			title="Audio and subtitles"
			subtitle={title}
			icon={AudioLines}
			onClose={onClose}
			busy={save.isPending}
		>
			{loading ? (
				<div className="flex justify-center py-6">
					<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
				</div>
			) : failed ? (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(failed, "The tracks could not load.")}
				</p>
			) : (
				<>
					<p className="text-sm text-muted-foreground">
						{kind === "movie"
							? "The player starts this movie with these tracks on this profile."
							: "The player starts every episode with these tracks on this profile. Picking a track in the player changes them too."}
					</p>
					<div className="space-y-2">
						<label
							className="text-sm font-medium"
							htmlFor="track-audio"
						>
							Audio
						</label>
						<SelectDropdown<string>
							id="track-audio"
							value={audioValue}
							options={audioOptions}
							onChange={setAudio}
							ariaLabel="Audio"
							className={DROPDOWN_CLASS}
						/>
					</div>
					<div className="space-y-2">
						<label
							className="text-sm font-medium"
							htmlFor="track-subtitles"
						>
							Subtitles
						</label>
						<SelectDropdown<string>
							id="track-subtitles"
							value={subtitleValue}
							options={subtitleOptions}
							onChange={setSubtitle}
							ariaLabel="Subtitles"
							className={DROPDOWN_CLASS}
						/>
					</div>
					{save.isError && (
						<p className="text-sm text-destructive" role="alert">
							{apiErrorMessage(
								save.error,
								"The tracks were not saved.",
							)}
						</p>
					)}
					<div className="flex justify-end gap-3 pt-2">
						<button
							type="button"
							onClick={onClose}
							className={PLAIN_BUTTON}
						>
							Cancel
						</button>
						<button
							type="button"
							onClick={() => save.mutate()}
							disabled={save.isPending}
							className={PRIMARY_BUTTON}
						>
							{save.isPending && (
								<Loader2 className="w-4 h-4 animate-spin" />
							)}
							Save
						</button>
					</div>
				</>
			)}
		</WatchDialog>
	);
}

// Add to collection

// The manual collections the account may change, each a switch that puts the title in or takes
// it out, and a field that makes a new collection holding the title.
export function CollectionPickerDialog({
	detail,
	onClose,
}: {
	detail: WatchDetail;
	onClose: () => void;
}) {
	const queryClient = useQueryClient();
	const { data, isPending } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "collections", "all"],
		queryFn: () => getWatchCollections(true),
		staleTime: 30_000,
	});
	const [inside, setInside] = useState<Set<number>>(
		() => new Set(detail.collections.map((entry) => entry.id)),
	);
	const [name, setName] = useState("");
	const [busyId, setBusyId] = useState<number | null>(null);
	const [error, setError] = useState<string | null>(null);
	const item = { mediaType: detail.mediaType, id: detail.id };
	const targets = (data ?? []).filter(
		(collection) =>
			collection.kind === "manual" &&
			collection.canEdit &&
			!collection.isSystem,
	);

	const refresh = () => {
		void queryClient.invalidateQueries({ queryKey: [WATCH_QUERY_KEY] });
	};

	const toggle = async (collectionId: number) => {
		setBusyId(collectionId);
		setError(null);
		const holding = inside.has(collectionId);
		await withCleanup(
			async () => {
				try {
					if (holding) await removeFromCollection(collectionId, item);
					else await addToCollection(collectionId, item);
					setInside((current) => {
						const next = new Set(current);
						if (holding) next.delete(collectionId);
						else next.add(collectionId);
						return next;
					});
					refresh();
				} catch (cause) {
					setError(
						apiErrorMessage(
							cause,
							"The collection did not change.",
						),
					);
				}
			},
			() => {
				setBusyId(null);
			},
		);
	};

	const create = useMutation({
		mutationFn: () =>
			createCollection({
				name: name.trim(),
				kind: "manual",
				items: [item],
			}),
		onSuccess: (created) => {
			setName("");
			setInside((current) => new Set(current).add(created.id));
			refresh();
		},
		onError: (cause) =>
			setError(apiErrorMessage(cause, "The collection was not made.")),
	});

	const submit = (event: FormEvent) => {
		event.preventDefault();
		if (name.trim()) create.mutate();
	};

	return (
		<WatchDialog
			title="Add to collection"
			subtitle={detail.title}
			icon={Library}
			onClose={onClose}
			busy={create.isPending}
		>
			{isPending ? (
				<div className="flex justify-center py-6">
					<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
				</div>
			) : targets.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					No collections to add to yet. Make one below.
				</p>
			) : (
				<ul
					className="space-y-1 overflow-y-auto"
					style={{ maxHeight: 280 }}
					aria-label="Collections"
				>
					{targets.map((collection) => {
						const holding = inside.has(collection.id);
						return (
							<li key={collection.id}>
								<button
									type="button"
									aria-pressed={holding}
									disabled={busyId !== null}
									onClick={() => void toggle(collection.id)}
									className="w-full flex items-center gap-3 px-3 py-2 rounded-lg text-left hover:bg-accent transition cursor-pointer disabled:opacity-50"
								>
									{busyId === collection.id ? (
										<Loader2 className="w-4 h-4 animate-spin" />
									) : holding ? (
										<Check className="w-4 h-4 text-primary" />
									) : (
										<Plus className="w-4 h-4 text-muted-foreground" />
									)}
									<span className="flex-1 min-w-0 truncate font-medium">
										{collection.name}
									</span>
									<span className="text-xs text-muted-foreground">
										{collection.itemCount === 1
											? "1 title"
											: `${collection.itemCount} titles`}
									</span>
								</button>
							</li>
						);
					})}
				</ul>
			)}
			<form onSubmit={submit} className="flex gap-2">
				<input
					value={name}
					onChange={(event) => setName(event.target.value)}
					placeholder="New collection name"
					aria-label="New collection name"
					maxLength={255}
					className="flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
				/>
				<button
					type="submit"
					disabled={create.isPending || !name.trim()}
					className="flex items-center gap-2 shrink-0 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
				>
					{create.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<FolderPlus className="w-4 h-4" />
					)}
					Create
				</button>
			</form>
			{error && (
				<p role="alert" className="text-sm text-destructive">
					{error}
				</p>
			)}
		</WatchDialog>
	);
}

// Delete

// Removes the title from the library after a confirm step. The files stay on disk unless the box is ticked.
export function DeleteTitleDialog({
	detail,
	onClose,
}: {
	detail: WatchDetail;
	onClose: () => void;
}) {
	const router = useRouter();
	const queryClient = useQueryClient();
	const toast = useToast();
	const [deleteFiles, setDeleteFiles] = useState(false);
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			deleteLibraryTitle(
				detail.mediaType as "movie" | "show" | "anime",
				detail.id,
				deleteFiles,
			),
		onSuccess: () => {
			void queryClient.invalidateQueries({ queryKey: [WATCH_QUERY_KEY] });
			toast.success(`${detail.title} was removed from the library`);
			router.push("/watch");
		},
	});
	const noun =
		detail.mediaType === "movie"
			? "movie"
			: detail.mediaType === "anime"
				? "anime"
				: "show";
	return (
		<WatchDialog
			title={`Delete ${noun}`}
			subtitle={detail.title}
			icon={Trash2}
			onClose={onClose}
			busy={remove.isPending}
		>
			<p className="text-sm">{detail.title} leaves the library.</p>
			<label className="flex items-start gap-3 text-sm cursor-pointer">
				<input
					type="checkbox"
					checked={deleteFiles}
					onChange={(event) => setDeleteFiles(event.target.checked)}
					className="mt-0.5 w-4 h-4 cursor-pointer"
				/>
				<span>
					Also delete the files from disk
					<span className="block text-muted-foreground">
						Without this, the files stay where they are. Extras such
						as featurettes and trailers stay on disk either way.
					</span>
				</span>
			</label>
			{remove.isError && (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(
						remove.error,
						"The title was not deleted.",
					)}
				</p>
			)}
			<div className="flex justify-end gap-3 pt-2">
				<button
					type="button"
					onClick={onClose}
					disabled={remove.isPending}
					className={PLAIN_BUTTON}
				>
					Cancel
				</button>
				<button
					type="button"
					onClick={() => remove.mutate()}
					disabled={remove.isPending}
					className={DANGER_BUTTON}
				>
					{remove.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Trash2 className="w-4 h-4" />
					)}
					Delete
				</button>
			</div>
		</WatchDialog>
	);
}

// Find intro and credits

// Starts the intro and credits analysis of an item and opens its results.
function useFindMarkers() {
	const toast = useToast();
	const [opened, setOpened] = useState<{
		mediaType: AnalyzedMediaType;
		mediaId: number;
		title: string;
		queued: number | null;
	} | null>(null);
	const start = useMutation({
		mutationFn: (target: {
			mediaType: AnalyzedMediaType;
			mediaId: number;
			title: string;
		}) =>
			analyzeItemNow(target.mediaType, target.mediaId).then((answer) => ({
				...target,
				queued: answer.files,
			})),
		onSuccess: (answer) => setOpened(answer),
		onError: (cause) =>
			toast.error("The search for the intro and credits did not start", {
				description: apiErrorMessage(cause, "Try again in a moment."),
			}),
	});
	const dialog = opened ? (
		<AnalysisDialog
			mediaType={opened.mediaType}
			mediaId={opened.mediaId}
			title={opened.title}
			queuedFiles={opened.queued}
			onClose={() => setOpened(null)}
		/>
	) : null;
	return { start: start.mutate, starting: start.isPending, dialog };
}

// Marking many episodes

// Marks a show, a season or everything up to an episode, then reloads what shows progress.
function useMarkSeries(detail: WatchDetail) {
	const queryClient = useQueryClient();
	return useMutation({
		mutationFn: (mark: Omit<SeriesMark, "showType" | "showId">) =>
			setSeriesWatched({
				showType: detail.mediaType as ShowType,
				showId: detail.id,
				...mark,
			}),
		onSuccess: () => refreshWatchState(queryClient),
	});
}

// The entries that mark episodes watched and unwatched, without the one that would change
// nothing. Episodes still to air do not count.
function markEntries(
	episodes: WatchEpisode[],
	labels: { watched: string; unwatched: string },
	mark: ReturnType<typeof useMarkSeries>,
	scope: Pick<SeriesMark, "seasonNumber" | "upToEpisodeId">,
): MenuEntry[] {
	const today = new Date().toISOString().slice(0, 10);
	const out = episodes.filter(
		(episode) =>
			episode.playable ||
			(!!episode.airDate && episode.airDate.slice(0, 10) <= today),
	);
	const seen = out.filter((episode) => episode.progress?.watched).length;
	const entries: MenuEntry[] = [];
	if (seen < out.length)
		entries.push({
			key: "mark-watched",
			label: labels.watched,
			icon: Eye,
			disabled: mark.isPending,
			onSelect: () => mark.mutate({ ...scope, watched: true }),
		});
	if (seen > 0)
		entries.push({
			key: "mark-unwatched",
			label: labels.unwatched,
			icon: EyeOff,
			disabled: mark.isPending,
			onSelect: () => mark.mutate({ ...scope, watched: false }),
		});
	return entries;
}

// The episodes from the first one to this one, among the regular episodes or the specials.
function episodesUpTo(
	detail: WatchDetail,
	episode: WatchEpisode,
): WatchEpisode[] {
	const special = episode.seasonNumber === 0;
	return detail.seasons
		.flatMap((season) => season.episodes)
		.filter(
			(other) =>
				(other.seasonNumber === 0) === special &&
				(other.seasonNumber < episode.seasonNumber ||
					(other.seasonNumber === episode.seasonNumber &&
						other.episodeNumber <= episode.episodeNumber)),
		);
}

// The More menu beside the season dropdown.
export function SeasonMoreMenu({
	season,
	label,
	detail,
}: {
	season: WatchSeason;
	label: string;
	detail: WatchDetail;
}) {
	const mark = useMarkSeries(detail);
	return (
		<WatchMenu
			label={`More for ${label}`}
			entries={markEntries(
				season.episodes,
				{
					watched: "Mark season as watched",
					unwatched: "Mark season as unwatched",
				},
				mark,
				{ seasonNumber: season.seasonNumber },
			)}
			buttonClassName="watch-focus shrink-0 p-2 rounded-full bg-white/10 text-muted-foreground hover:bg-white/20 hover:text-foreground transition cursor-pointer"
			iconClassName="w-4 h-4"
		/>
	);
}

// The More menu of a detail page

type OpenDialog =
	| "collections"
	| "tracks"
	| "info"
	| "download"
	| "delete"
	| null;

// The episode a show's menu acts on, the next one to play, else the first with a file.
export function menuEpisode(detail: WatchDetail): WatchEpisode | null {
	const episodes = detail.seasons.flatMap((season) => season.episodes);
	return (
		episodes.find((episode) => episode.id === detail.next?.id) ??
		episodes.find((episode) => episode.playable) ??
		null
	);
}

export function DetailMoreMenu({
	detail,
	buttonClassName,
}: {
	detail: WatchDetail;
	buttonClassName: string;
}) {
	const [dialog, setDialog] = useState<OpenDialog>(null);
	const markers = useFindMarkers();
	const markSeries = useMarkSeries(detail);
	if (detail.mediaType === "album") return null;
	const series = detail.mediaType !== "movie";
	const episode = series ? menuEpisode(detail) : null;
	const fileTarget: { mediaType: MediaInfoType; id: number } | null = series
		? episode
			? { mediaType: episode.mediaType, id: episode.id }
			: null
		: detail.playable
			? { mediaType: "movie", id: detail.id }
			: null;
	const fileTitle =
		series && episode
			? `${detail.title}, S${episode.seasonNumber}E${episode.episodeNumber} ${episode.title}`
			: detail.title;
	const actions = detail.actions;
	const downloadTarget: DownloadTarget | null = !actions.canDownload
		? null
		: series
			? episode
				? {
						kind: "season",
						showType: detail.mediaType as "show" | "anime",
						showId: detail.id,
						seasonNumber: episode.seasonNumber,
					}
				: null
			: detail.playable
				? { kind: "item", mediaType: "movie", mediaId: detail.id }
				: null;

	const entries: MenuEntry[] = [];
	if (actions.canEditCollections)
		entries.push({
			key: "collections",
			label: "Add to collection",
			icon: Library,
			onSelect: () => setDialog("collections"),
		});
	if (fileTarget)
		entries.push(
			{
				key: "tracks",
				label: "Audio and subtitles",
				icon: AudioLines,
				onSelect: () => setDialog("tracks"),
			},
			{
				key: "info",
				label: "Media info",
				icon: Info,
				onSelect: () => setDialog("info"),
			},
		);
	if (series)
		entries.push(
			...markEntries(
				detail.seasons.flatMap((season) => season.episodes),
				{
					watched: "Mark all as watched",
					unwatched: "Mark all as unwatched",
				},
				markSeries,
				{},
			),
		);
	if (actions.canAnalyze && (detail.playable || episode))
		entries.push({
			key: "markers",
			label: "Find intro and credits",
			icon: ScanSearch,
			disabled: markers.starting,
			onSelect: () =>
				markers.start({
					mediaType: detail.mediaType as AnalyzedMediaType,
					mediaId: detail.id,
					title: detail.title,
				}),
		});
	if (downloadTarget)
		entries.push({
			key: "download",
			label:
				downloadTarget.kind === "season"
					? `Download season ${downloadTarget.seasonNumber} to device`
					: "Download to device",
			icon: HardDriveDownload,
			onSelect: () => setDialog("download"),
		});
	if (actions.canDelete)
		entries.push({
			key: "delete",
			label: "Delete",
			icon: Trash2,
			danger: true,
			onSelect: () => setDialog("delete"),
		});

	const close = () => setDialog(null);
	return (
		<>
			<WatchMenu
				label={`More for ${detail.title}`}
				entries={entries}
				buttonClassName={buttonClassName}
			/>
			{dialog === "collections" && (
				<CollectionPickerDialog detail={detail} onClose={close} />
			)}
			{dialog === "tracks" && fileTarget && (
				<TrackChoicesDialog
					kind={detail.mediaType as ShowPreferenceKind}
					ownerId={detail.id}
					fileType={fileTarget.mediaType}
					fileId={fileTarget.id}
					title={detail.title}
					onClose={close}
				/>
			)}
			{dialog === "info" && fileTarget && (
				<MediaInfoDialog
					mediaType={fileTarget.mediaType}
					id={fileTarget.id}
					title={fileTitle}
					onClose={close}
				/>
			)}
			{dialog === "download" && downloadTarget && (
				<DownloadDialog
					target={downloadTarget}
					title={detail.title}
					onClose={close}
				/>
			)}
			{dialog === "delete" && (
				<DeleteTitleDialog detail={detail} onClose={close} />
			)}
			{markers.dialog}
		</>
	);
}

// The More menu of one episode row.
export function EpisodeMoreMenu({
	episode,
	detail,
}: {
	episode: WatchEpisode;
	detail: WatchDetail;
}) {
	const queryClient = useQueryClient();
	const [infoOpen, setInfoOpen] = useState(false);
	const [versionsOpen, setVersionsOpen] = useState(false);
	const markers = useFindMarkers();
	const watched = episode.progress?.watched === true;
	const label = `S${episode.seasonNumber}E${episode.episodeNumber} ${episode.title}`;
	const versions = episode.versions ?? [];
	const mark = useMutation({
		mutationFn: () =>
			setWatched(
				episode.mediaType as PlaybackMediaType,
				episode.id,
				!watched,
			),
		onSuccess: () => refreshWatchState(queryClient),
	});
	const markSeries = useMarkSeries(detail);

	const entries: MenuEntry[] = [
		{
			key: "watched",
			label: watched ? "Mark as unwatched" : "Mark as watched",
			icon: watched ? EyeOff : Eye,
			disabled: mark.isPending,
			onSelect: () => mark.mutate(),
		},
	];
	// The first episode has nothing before it, so the entry above covers it.
	const upToHere = episodesUpTo(detail, episode);
	if (upToHere.length > 1)
		entries.push(
			...markEntries(
				upToHere,
				{
					watched: "Mark watched up to here",
					unwatched: "Mark unwatched up to here",
				},
				markSeries,
				{ upToEpisodeId: episode.id },
			),
		);
	if (episode.playable)
		entries.push(
			{
				key: "restart",
				label: "Play from start",
				icon: RotateCcw,
				href: playHref(episode.mediaType, episode.id, 0),
			},
			{
				key: "info",
				label: "Media info",
				icon: Info,
				onSelect: () => setInfoOpen(true),
			},
		);
	if (episode.playable && versions.length > 1)
		entries.push({
			key: "version",
			label: "Choose version",
			icon: Layers,
			onSelect: () => setVersionsOpen(true),
		});
	// The extras about this episode, such as a Rebels Recon "Inside" featurette, named with their group.
	for (const extra of episode.extras ?? [])
		entries.push({
			key: `extra-${extra.id}`,
			label: extra.group ? `${extra.group}, ${extra.title}` : extra.title,
			icon: Clapperboard,
			href: playHref("extra", extra.id),
		});
	if (episode.playable && detail.actions.canAnalyze)
		entries.push({
			key: "markers",
			label: "Find intro and credits",
			icon: ScanSearch,
			disabled: markers.starting,
			onSelect: () =>
				markers.start({
					mediaType: episode.mediaType,
					mediaId: episode.id,
					title: `${detail.title}, ${label}`,
				}),
		});

	return (
		<>
			<WatchMenu
				label={`More for episode ${episode.episodeNumber}, ${episode.title}`}
				entries={entries}
				buttonClassName="watch-focus shrink-0 p-2 rounded-full bg-white/10 text-muted-foreground hover:bg-white/20 hover:text-foreground transition cursor-pointer"
				iconClassName="w-4 h-4"
			/>
			{infoOpen && (
				<MediaInfoDialog
					mediaType={episode.mediaType}
					id={episode.id}
					title={`${detail.title}, ${label}`}
					onClose={() => setInfoOpen(false)}
				/>
			)}
			{versionsOpen && (
				<EpisodeVersionDialog
					mediaType={episode.mediaType}
					episodeId={episode.id}
					versions={versions}
					title={`${detail.title}, ${label}`}
					onClose={() => setVersionsOpen(false)}
				/>
			)}
			{markers.dialog}
		</>
	);
}
