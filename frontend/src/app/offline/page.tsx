"use client";

import {
	Suspense,
	useCallback,
	useEffect,
	useMemo,
	useState,
	useSyncExternalStore,
} from "react";
import { useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertCircle,
	CheckCircle,
	CloudOff,
	HardDrive,
	HardDriveDownload,
	Loader2,
	Monitor,
	Pause,
	Play,
	RefreshCw,
	ShieldCheck,
	Smartphone,
	Trash2,
} from "lucide-react";
import PageHeader from "@/components/PageHeader";
import ConfirmModal from "@/components/ConfirmModal";
import OfflinePlayer from "@/components/offline/OfflinePlayer";
import { useActiveProfile } from "@/components/watch/useViewerProfiles";
import { usePermissions } from "@/contexts/PermissionContext";
import {
	DEVICE_DOWNLOADS_QUERY_KEY,
	deleteServerDownload,
	getDownloadSpace,
	listDownloads,
	saveDownloadSpace,
	type DownloadDevice,
	type ServerDownload,
} from "@/lib/api/offline";
import { formatBytes } from "@/lib/format";
import { pageWidthClass } from "@/lib/pageLayout";
import {
	allDownloads,
	isOfflineStorageSupported,
	type LocalDownload,
} from "@/lib/offline/db";
import { EXPIRED_MESSAGE, playRefusal } from "@/lib/offline/licence";
import {
	adoptServerDownload,
	removeDeviceDownload,
	setDownloadPaused,
	subscribeOfflineChanges,
	syncOfflineDownloads,
} from "@/lib/offline/manager";
import {
	downloadsFor,
	rememberedViewer,
	viewerFrom,
	type OfflineViewer,
} from "@/lib/offline/viewer";
import {
	requestPersistentStorage,
	storageSummary,
	type StorageSummary,
} from "@/lib/offline/storage";

const SERVER_STATUS_LABELS: Record<string, string> = {
	queued: "Waiting for the server",
	preparing: "Server preparing",
	ready: "Ready to save",
	failed: "Could not be prepared",
	stored: "Saved",
};

function subscribeOnline(callback: () => void): () => void {
	window.addEventListener("online", callback);
	window.addEventListener("offline", callback);
	return () => {
		window.removeEventListener("online", callback);
		window.removeEventListener("offline", callback);
	};
}

function useOnline(): boolean {
	return useSyncExternalStore(
		subscribeOnline,
		() => navigator.onLine,
		() => true,
	);
}

// The profile watching, as the server says or as this browser last knew it. The second value is
// true until either is known.
function useOfflineViewer(online: boolean): [OfflineViewer | null, boolean] {
	const { data: profile, isPending } = useActiveProfile(online);
	const [remembered, setRemembered] = useState<OfflineViewer | null>(null);
	const [read, setRead] = useState(false);
	useEffect(() => {
		// The stored profile is read after the first render, which the server also makes.
		const timer = window.setTimeout(() => {
			setRemembered(rememberedViewer());
			setRead(true);
		}, 0);
		return () => window.clearTimeout(timer);
	}, []);
	const viewer = useMemo(
		() => (profile ? viewerFrom(profile) : remembered),
		[profile, remembered],
	);
	return [viewer, !viewer && (!read || (online && isPending))];
}

function useLocalDownloads(): [LocalDownload[] | null, () => void] {
	const [downloads, setDownloads] = useState<LocalDownload[] | null>(null);
	const reload = useCallback(() => {
		const loading = isOfflineStorageSupported()
			? allDownloads()
			: Promise.resolve([]);
		loading.then(setDownloads).catch(() => setDownloads([]));
	}, []);
	useEffect(() => {
		reload();
		return subscribeOfflineChanges(reload);
	}, [reload]);
	return [downloads, reload];
}

function ProgressBar({ value }: { value: number }) {
	const percent = Math.round(Math.min(Math.max(value, 0), 1) * 100);
	return (
		<div
			className="h-1.5 w-full bg-muted rounded-full overflow-hidden"
			role="progressbar"
			aria-valuemin={0}
			aria-valuemax={100}
			aria-valuenow={percent}
		>
			<div
				className="h-full bg-primary"
				style={{ width: `${percent}%` }}
			/>
		</div>
	);
}

function localStatus(download: LocalDownload): {
	text: string;
	progress: number | null;
} {
	if (download.refusal) return { text: download.refusal, progress: null };
	switch (download.state) {
		case "preparing":
			return {
				text: `Server preparing, ${Math.round(download.serverProgress * 100)}%`,
				progress: download.serverProgress,
			};
		case "downloading":
		case "paused": {
			const total = download.totalBytes;
			const share = total ? download.storedBytes / total : 0;
			const amount = total
				? `${formatBytes(download.storedBytes)} of ${formatBytes(total)}`
				: formatBytes(download.storedBytes);
			return {
				text: `${download.state === "paused" ? "Paused" : "Saving"}, ${amount}`,
				progress: share,
			};
		}
		case "failed":
			return {
				text:
					download.error ?? "The server could not prepare this file.",
				progress: null,
			};
		default: {
			const refusal = playRefusal(download);
			return {
				text:
					refusal?.kind === "expired"
						? EXPIRED_MESSAGE
						: `Saved, ${formatBytes(download.storedBytes)}`,
				progress: null,
			};
		}
	}
}

function LocalRow({
	download,
	onPlay,
	onDelete,
}: {
	download: LocalDownload;
	onPlay: () => void;
	onDelete: () => void;
}) {
	const status = localStatus(download);
	const playable = playRefusal(download) === null;
	const problem =
		!!download.refusal ||
		download.state === "failed" ||
		playRefusal(download)?.kind === "expired";
	return (
		<div
			className="bg-card border border-border rounded-xl p-4 flex items-center gap-4"
			data-testid={`local-download-${download.id}`}
		>
			{download.posterUrl ? (
				// A poster from TMDB, which loads only while online. The icon shows otherwise.
				// eslint-disable-next-line @next/next/no-img-element
				<img
					src={download.posterUrl}
					alt=""
					className="w-12 h-16 object-cover rounded shrink-0"
				/>
			) : (
				<HardDrive className="w-6 h-6 text-primary shrink-0" />
			)}
			<div className="flex-1 min-w-0 space-y-1">
				<p className="font-semibold truncate">{download.title}</p>
				<p className="text-xs text-muted-foreground truncate">
					{[download.subtitle, download.qualityLabel]
						.filter(Boolean)
						.join(", ")}
				</p>
				<p
					className={`text-xs ${problem ? "text-destructive" : "text-muted-foreground"}`}
					data-testid="download-status"
				>
					{status.text}
				</p>
				{status.progress !== null && (
					<ProgressBar value={status.progress} />
				)}
			</div>
			{(download.state === "downloading" ||
				download.state === "paused") &&
				!download.refusal && (
					<button
						onClick={() =>
							void setDownloadPaused(
								download.id,
								download.state === "downloading",
							)
						}
						className="p-1.5 rounded text-muted-foreground hover:bg-muted transition cursor-pointer"
						aria-label={
							download.state === "downloading"
								? `Pause ${download.title}`
								: `Continue ${download.title}`
						}
					>
						{download.state === "downloading" ? (
							<Pause className="w-4 h-4" />
						) : (
							<RefreshCw className="w-4 h-4" />
						)}
					</button>
				)}
			{playable && (
				<button
					onClick={onPlay}
					className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
					aria-label={`Play ${download.title}`}
				>
					<Play className="w-4 h-4" />
					Play
				</button>
			)}
			<button
				onClick={onDelete}
				className="p-1.5 rounded text-destructive hover:bg-destructive/20 transition cursor-pointer"
				aria-label={`Delete ${download.title}`}
			>
				<Trash2 className="w-4 h-4" />
			</button>
		</div>
	);
}

function StorageCard({ count }: { count: number }) {
	const [summary, setSummary] = useState<StorageSummary | null>(null);
	const refresh = useCallback(() => {
		storageSummary()
			.then(setSummary)
			.catch(() => setSummary(null));
	}, []);
	useEffect(() => {
		refresh();
	}, [refresh, count]);
	if (!summary) return null;
	const share =
		summary.usedBytes !== null && summary.quotaBytes
			? summary.usedBytes / summary.quotaBytes
			: null;
	return (
		<div className="bg-card border border-border rounded-xl p-4 space-y-3">
			<div className="flex items-center gap-2">
				<HardDrive className="w-5 h-5 text-primary" />
				<p className="font-semibold">Storage on this device</p>
			</div>
			{!summary.supported && (
				<p className="text-sm text-destructive">
					This browser can't keep files for offline viewing.
				</p>
			)}
			{summary.usedBytes !== null && (
				<p
					className="text-sm text-muted-foreground"
					data-testid="storage-used"
				>
					{formatBytes(summary.usedBytes)} used,{" "}
					{formatBytes(
						summary.quotaBytes !== null
							? Math.max(
									summary.quotaBytes - summary.usedBytes,
									0,
								)
							: null,
						"unknown",
					)}{" "}
					available
				</p>
			)}
			{share !== null && <ProgressBar value={share} />}
			{summary.persisted ? (
				<p className="flex items-center gap-2 text-sm text-muted-foreground">
					<ShieldCheck className="w-4 h-4" />
					The browser keeps these downloads when space runs low.
				</p>
			) : (
				<button
					onClick={() =>
						void requestPersistentStorage().then(refresh)
					}
					className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
				>
					<ShieldCheck className="w-4 h-4" />
					Keep downloads when space runs low
				</button>
			)}
		</div>
	);
}

function ServerSpaceCard() {
	const queryClient = useQueryClient();
	const { data } = useQuery({
		queryKey: [DEVICE_DOWNLOADS_QUERY_KEY, "space"],
		queryFn: getDownloadSpace,
	});
	// What the administrator typed, or null while the field shows the stored value.
	const [edited, setEdited] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	if (!data) return null;
	const value = edited ?? String(data.gigabytes);
	const save = async () => {
		setError(null);
		try {
			await saveDownloadSpace(Number(value));
			setEdited(null);
			await queryClient.invalidateQueries({
				queryKey: [DEVICE_DOWNLOADS_QUERY_KEY, "space"],
			});
		} catch (failure) {
			setError((failure as Error).message);
		}
	};
	return (
		<div className="bg-card border border-border rounded-xl p-4 space-y-3">
			<p className="font-semibold">Server space for device downloads</p>
			<p className="text-sm text-muted-foreground">
				Converted files wait in the stream cache until every device
				saved them. {formatBytes(data.usedBytes)} in use now.
			</p>
			<div className="flex items-center gap-2">
				<input
					type="number"
					min={1}
					value={value}
					onChange={(event) => setEdited(event.target.value)}
					className="w-28 px-3 py-2 bg-background border border-border rounded-lg"
					aria-label="Server space in gigabytes"
				/>
				<span className="text-sm text-muted-foreground">GB</span>
				<button
					onClick={() => void save()}
					disabled={String(data.gigabytes) === value}
					className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
				>
					Save
				</button>
			</div>
			{error && <p className="text-sm text-destructive">{error}</p>}
		</div>
	);
}

function OtherDevice({
	device,
	onDelete,
}: {
	device: DownloadDevice;
	onDelete: (download: ServerDownload) => void;
}) {
	const DeviceIcon = /phone|tablet|iPad/i.test(device.deviceName)
		? Smartphone
		: Monitor;
	const total = device.downloads.reduce(
		(sum, download) => sum + (download.sizeBytes ?? 0),
		0,
	);
	return (
		<div className="bg-card border border-border rounded-xl p-4 space-y-3">
			<div className="flex items-center gap-2">
				<DeviceIcon className="w-5 h-5 text-primary" />
				<p className="font-semibold">
					{device.deviceName}, {device.browser}
				</p>
				<span className="text-xs text-muted-foreground">
					{formatBytes(total)}
				</span>
			</div>
			{device.downloads.map((download) => (
				<div
					key={download.id}
					className="flex items-center gap-3 text-sm"
				>
					<div className="flex-1 min-w-0">
						<p className="truncate">
							{download.media?.title ?? "Untitled"}
						</p>
						<p className="text-xs text-muted-foreground truncate">
							{[
								download.qualityLabel,
								download.storedAt
									? "Saved"
									: SERVER_STATUS_LABELS[download.status],
								download.sizeBytes
									? formatBytes(download.sizeBytes)
									: null,
							]
								.filter(Boolean)
								.join(", ")}
						</p>
					</div>
					<button
						onClick={() => onDelete(download)}
						className="p-1.5 rounded text-destructive hover:bg-destructive/20 transition cursor-pointer"
						aria-label={`Remove ${download.media?.title ?? "download"} from ${device.deviceName}`}
					>
						<Trash2 className="w-4 h-4" />
					</button>
				</div>
			))}
		</div>
	);
}

function OfflineDownloads() {
	const searchParams = useSearchParams();
	const online = useOnline();
	const queryClient = useQueryClient();
	const { hasPermission } = usePermissions();
	const [stored, reloadLocal] = useLocalDownloads();
	const [viewer, viewerPending] = useOfflineViewer(online);
	const kids = viewer?.isKids === true;
	const local =
		stored === null || viewerPending ? null : downloadsFor(viewer, stored);
	const [playingId, setPlayingId] = useState<number | null>(() => {
		const value = Number(searchParams.get("play"));
		return Number.isInteger(value) && value > 0 ? value : null;
	});
	const [pendingDelete, setPendingDelete] = useState<
		| { kind: "local"; download: LocalDownload }
		| { kind: "server"; download: ServerDownload; device: string }
		| null
	>(null);
	const { data: server, refetch } = useQuery({
		queryKey: [DEVICE_DOWNLOADS_QUERY_KEY],
		queryFn: listDownloads,
		enabled: online,
		refetchInterval: online ? 15_000 : false,
		retry: false,
	});

	useEffect(() => {
		const onPop = () => {
			const value = Number(
				new URLSearchParams(location.search).get("play"),
			);
			setPlayingId(Number.isInteger(value) && value > 0 ? value : null);
		};
		window.addEventListener("popstate", onPop);
		return () => window.removeEventListener("popstate", onPop);
	}, []);

	// Asks for licences refused earlier too, since the device may have signed in again.
	useEffect(() => {
		if (online) void syncOfflineDownloads(true);
	}, [online]);

	const play = (id: number) => {
		window.history.pushState(null, "", `/offline?play=${id}`);
		setPlayingId(id);
	};
	const exitPlayer = () => {
		setPlayingId(null);
		window.history.replaceState(null, "", "/offline");
		reloadLocal();
		void syncOfflineDownloads();
	};

	const playing = local?.find((download) => download.id === playingId);
	if (playingId !== null && playing) {
		return (
			<OfflinePlayer
				download={playing}
				viewer={viewer}
				onExit={exitPlayer}
			/>
		);
	}

	const localIds = new Set((stored ?? []).map((download) => download.id));
	const currentDevice = server?.devices.find((device) => device.current);
	const notHere = (currentDevice?.downloads ?? []).filter(
		(download) =>
			!localIds.has(download.id) &&
			(!kids || download.profileId === viewer?.id),
	);
	const others = kids
		? []
		: (server?.devices ?? []).filter((device) => !device.current);

	const confirmDelete = async () => {
		const target = pendingDelete;
		setPendingDelete(null);
		if (!target) return;
		if (target.kind === "local") {
			await removeDeviceDownload(target.download.id);
		} else {
			await deleteServerDownload(target.download.id).catch(() => {});
		}
		await queryClient.invalidateQueries({
			queryKey: [DEVICE_DOWNLOADS_QUERY_KEY],
		});
		void refetch();
	};

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Downloads on This Device"
				description="Movies, episodes and music saved to watch and listen without a connection"
				gradientFrom="cyan-600/10"
				gradientVia="blue-600/10"
				gradientTo="indigo-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8 space-y-4`}>
				{!online && (
					<div className="flex items-center gap-2 bg-card border border-border rounded-xl p-4 text-sm">
						<CloudOff className="w-5 h-5 text-muted-foreground shrink-0" />
						You are offline. Saved downloads still play, and watch
						progress is sent once you are back online.
					</div>
				)}
				<StorageCard count={local?.length ?? 0} />
				{local === null && (
					<p className="flex items-center gap-2 text-sm text-muted-foreground">
						<Loader2 className="w-4 h-4 animate-spin" />
						Loading
					</p>
				)}
				{local !== null &&
					local.length === 0 &&
					notHere.length === 0 && (
						<div className="bg-card border border-border rounded-xl p-6 text-center text-sm text-muted-foreground space-y-2">
							<HardDriveDownload className="w-8 h-8 mx-auto" />
							<p>
								Nothing is saved on this device. Open a movie,
								an episode, a season or an album and choose
								Download to this device.
							</p>
						</div>
					)}
				{(local ?? []).map((download) => (
					<LocalRow
						key={download.id}
						download={download}
						onPlay={() => play(download.id)}
						onDelete={() =>
							setPendingDelete({ kind: "local", download })
						}
					/>
				))}
				{notHere.map((download) => (
					<div
						key={download.id}
						className="bg-card border border-border rounded-xl p-4 flex items-center gap-4"
					>
						<AlertCircle className="w-6 h-6 text-muted-foreground shrink-0" />
						<div className="flex-1 min-w-0">
							<p className="font-semibold truncate">
								{download.media?.title ?? "Untitled"}
							</p>
							<p className="text-xs text-muted-foreground">
								Listed for this device. This browser has no copy
								yet.
							</p>
						</div>
						<button
							onClick={() => void adoptServerDownload(download)}
							className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
						>
							<HardDriveDownload className="w-4 h-4" />
							Save here
						</button>
					</div>
				))}
				{others.length > 0 && (
					<>
						<h2 className="text-lg font-semibold pt-4">
							Your other devices
						</h2>
						{others.map((device) => (
							<OtherDevice
								key={device.sessionId}
								device={device}
								onDelete={(download) =>
									setPendingDelete({
										kind: "server",
										download,
										device: device.deviceName,
									})
								}
							/>
						))}
					</>
				)}
				{online && local !== null && local.length > 0 && (
					<p className="flex items-center gap-2 text-xs text-muted-foreground">
						<CheckCircle className="w-4 h-4 shrink-0" />
						Licences renew while this device is online. A download
						stops playing when this device is signed out or the
						account loses the right to download.
					</p>
				)}
				{online && !kids && hasPermission("system.admin") && (
					<ServerSpaceCard />
				)}
			</div>
			<ConfirmModal
				isOpen={pendingDelete !== null}
				title="Delete download"
				message={
					pendingDelete?.kind === "server"
						? `Remove ${pendingDelete.download.media?.title ?? "this download"} from ${pendingDelete.device}? That device stops playing it at its next check.`
						: `Delete ${pendingDelete?.download.title ?? "this download"} from this device?`
				}
				confirmText="Delete"
				variant="danger"
				onConfirm={() => void confirmDelete()}
				onCancel={() => setPendingDelete(null)}
			/>
		</div>
	);
}

export default function OfflinePage() {
	return (
		<Suspense
			fallback={
				<div className="w-full h-full flex items-center justify-center">
					<Loader2 className="w-12 h-12 animate-spin" />
				</div>
			}
		>
			<OfflineDownloads />
		</Suspense>
	);
}
