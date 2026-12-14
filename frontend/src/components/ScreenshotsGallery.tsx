"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Camera,
	ChevronLeft,
	ChevronRight,
	Captions,
	Download,
	ImageOff,
	Loader2,
	Maximize2,
	Trash2,
	X,
} from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import { useToast } from "@/components/toast/ToastProvider";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	deleteScreenshot,
	downloadScreenshot,
	fetchScreenshotImage,
	listScreenshots,
	SCREENSHOT_PAGE_SIZE,
	screenshotImageUrl,
	SCREENSHOTS_QUERY_KEY,
	type Screenshot,
} from "@/lib/api/screenshots";
import { apiErrorMessage } from "@/lib/apiError";
import { formatTimecode } from "@/lib/playback/time";

const ICON_BUTTON_CLASS =
	"p-2 rounded-lg bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50";

// The image of a screenshot. Its own link loads first, and when that needs the sign-in the
// bytes are read with it instead.
function ScreenshotImage({
	shot,
	className,
	style,
}: {
	shot: Screenshot;
	className?: string;
	style?: React.CSSProperties;
}) {
	const [fallback, setFallback] = useState<{
		id: number;
		url: string | null;
		failed: boolean;
	} | null>(null);
	const current = fallback?.id === shot.id ? fallback : null;
	useEffect(() => {
		const url = current?.url;
		return () => {
			if (url) URL.revokeObjectURL(url);
		};
	}, [current?.url]);
	if (current?.failed)
		return (
			<div
				className={`flex items-center justify-center bg-muted text-muted-foreground ${className ?? ""}`}
				style={style}
			>
				<ImageOff className="w-6 h-6" />
			</div>
		);
	return (
		// eslint-disable-next-line @next/next/no-img-element -- Served by this server with its own sign-in.
		<img
			src={current?.url ?? screenshotImageUrl(shot)}
			alt={`${shot.title} at ${formatTimecode(shot.position)}`}
			loading="lazy"
			className={className}
			style={style}
			onError={() => {
				if (current) {
					setFallback({ id: shot.id, url: null, failed: true });
					return;
				}
				fetchScreenshotImage(shot.id).then(
					(blob) =>
						setFallback({
							id: shot.id,
							url: URL.createObjectURL(blob),
							failed: false,
						}),
					() => setFallback({ id: shot.id, url: null, failed: true }),
				);
			}}
		/>
	);
}

function takenOn(shot: Screenshot): string {
	const date = new Date(shot.createdAt);
	return Number.isNaN(date.getTime())
		? ""
		: date.toLocaleDateString(undefined, {
				year: "numeric",
				month: "short",
				day: "numeric",
			});
}

// A screenshot at full size over the page, with download and delete.
function ScreenshotViewer({
	shot,
	onClose,
	onDownload,
	onDelete,
}: {
	shot: Screenshot;
	onClose: () => void;
	onDownload: () => void;
	onDelete: () => void;
}) {
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });
	return (
		<div
			className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-label={`${shot.title} screenshot`}
				className="w-full max-w-5xl bg-card text-card-foreground border border-border rounded-xl shadow-2xl overflow-hidden flex flex-col"
				style={{ maxHeight: "calc(100vh - 32px)" }}
			>
				<div className="flex items-center gap-2 px-4 py-3 border-b border-border">
					<div className="flex-1 min-w-0">
						<p className="font-semibold truncate">{shot.title}</p>
						<p className="text-xs text-muted-foreground font-mono">
							{formatTimecode(shot.position)} · {shot.width} ×{" "}
							{shot.height}
						</p>
					</div>
					<button
						type="button"
						onClick={onDownload}
						className={ICON_BUTTON_CLASS}
						aria-label="Download"
						title="Download"
					>
						<Download className="w-4 h-4" />
					</button>
					<button
						type="button"
						onClick={onDelete}
						className={ICON_BUTTON_CLASS}
						aria-label="Delete"
						title="Delete"
					>
						<Trash2 className="w-4 h-4" />
					</button>
					<button
						type="button"
						onClick={onClose}
						className={ICON_BUTTON_CLASS}
						aria-label="Close"
						title="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<div
					className="flex items-center justify-center bg-black"
					style={{ minHeight: 0 }}
				>
					<ScreenshotImage
						shot={shot}
						className="w-full object-contain"
						style={{ maxHeight: "calc(100vh - 120px)" }}
					/>
				</div>
			</div>
		</div>
	);
}

// The user's screenshots, newest first, to open, download and delete.
export default function ScreenshotsGallery() {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [page, setPage] = useState(1);
	const [openShot, setOpenShot] = useState<Screenshot | null>(null);
	const [confirmShot, setConfirmShot] = useState<Screenshot | null>(null);
	const [downloading, setDownloading] = useState<number | null>(null);

	const { data, isPending, error } = useQuery({
		queryKey: [SCREENSHOTS_QUERY_KEY, page],
		queryFn: () => listScreenshots(page),
	});
	const shots = data?.items ?? [];
	const pages = Math.max(
		1,
		Math.ceil((data?.total ?? 0) / SCREENSHOT_PAGE_SIZE),
	);

	const remove = useMutation({
		mutationFn: (shot: Screenshot) => deleteScreenshot(shot.id),
		onSuccess: (_, shot) => {
			if (openShot?.id === shot.id) setOpenShot(null);
			void queryClient.invalidateQueries({
				queryKey: [SCREENSHOTS_QUERY_KEY],
			});
		},
		onError: (failure: unknown) =>
			toast.error("Couldn't delete the screenshot", {
				description: apiErrorMessage(failure, ""),
			}),
	});

	const download = (shot: Screenshot) => {
		setDownloading(shot.id);
		downloadScreenshot(shot)
			.catch((failure: unknown) =>
				toast.error("Couldn't download the screenshot", {
					description: apiErrorMessage(failure, ""),
				}),
			)
			.finally(() => setDownloading(null));
	};

	return (
		<div className="bg-card border border-border rounded-lg p-4 sm:p-6">
			<h2 className="text-2xl font-bold mb-2 flex items-center gap-2">
				<Camera className="w-6 h-6" />
				Screenshots
			</h2>
			<p className="text-sm text-muted-foreground mb-6">
				Frames saved from the player at full resolution. Take one from
				the player&apos;s More menu or with the s key.
			</p>

			{isPending ? (
				<div className="flex items-center justify-center py-8">
					<Loader2 className="w-6 h-6 animate-spin text-primary" />
				</div>
			) : error ? (
				<p role="alert" className="text-sm text-destructive">
					{apiErrorMessage(
						error,
						"The screenshots could not be loaded.",
					)}
				</p>
			) : shots.length === 0 ? (
				<p className="text-sm text-muted-foreground py-8 text-center">
					No screenshots yet
				</p>
			) : (
				<ul
					className="grid gap-4"
					style={{
						gridTemplateColumns:
							"repeat(auto-fill, minmax(min(100%, 220px), 1fr))",
					}}
				>
					{shots.map((shot) => (
						<li
							key={shot.id}
							className="rounded-lg border border-border overflow-hidden bg-background flex flex-col"
						>
							<button
								type="button"
								onClick={() => setOpenShot(shot)}
								className="relative block w-full bg-black cursor-pointer"
								style={{ aspectRatio: "16 / 9" }}
								aria-label={`Open ${shot.title} at ${formatTimecode(shot.position)}`}
							>
								<ScreenshotImage
									shot={shot}
									className="absolute inset-0 w-full h-full object-contain"
								/>
							</button>
							<div className="flex items-center gap-2 p-2">
								<div className="flex-1 min-w-0">
									<p className="text-sm font-medium truncate">
										{shot.title}
									</p>
									<p className="text-xs text-muted-foreground flex items-center gap-1">
										<span className="font-mono">
											{formatTimecode(shot.position)}
										</span>
										{shot.withSubtitles && (
											<Captions
												className="w-3 h-3"
												aria-label="With subtitles"
											/>
										)}
										<span className="truncate">
											{takenOn(shot)}
										</span>
									</p>
								</div>
								<button
									type="button"
									onClick={() => setOpenShot(shot)}
									className={ICON_BUTTON_CLASS}
									aria-label="Open"
									title="Open"
								>
									<Maximize2 className="w-4 h-4" />
								</button>
								<button
									type="button"
									onClick={() => download(shot)}
									disabled={downloading === shot.id}
									className={ICON_BUTTON_CLASS}
									aria-label="Download"
									title="Download"
								>
									{downloading === shot.id ? (
										<Loader2 className="w-4 h-4 animate-spin" />
									) : (
										<Download className="w-4 h-4" />
									)}
								</button>
								<button
									type="button"
									onClick={() => setConfirmShot(shot)}
									className={ICON_BUTTON_CLASS}
									aria-label="Delete"
									title="Delete"
								>
									<Trash2 className="w-4 h-4" />
								</button>
							</div>
						</li>
					))}
				</ul>
			)}

			{pages > 1 && (
				<div className="flex items-center justify-center gap-3 mt-6">
					<button
						type="button"
						onClick={() =>
							setPage((value) => Math.max(1, value - 1))
						}
						disabled={page <= 1}
						className={ICON_BUTTON_CLASS}
						aria-label="Previous page"
					>
						<ChevronLeft className="w-4 h-4" />
					</button>
					<span className="text-sm text-muted-foreground">
						Page {page} of {pages}
					</span>
					<button
						type="button"
						onClick={() =>
							setPage((value) => Math.min(pages, value + 1))
						}
						disabled={page >= pages}
						className={ICON_BUTTON_CLASS}
						aria-label="Next page"
					>
						<ChevronRight className="w-4 h-4" />
					</button>
				</div>
			)}

			{openShot && (
				<ScreenshotViewer
					shot={openShot}
					onClose={() => setOpenShot(null)}
					onDownload={() => download(openShot)}
					onDelete={() => setConfirmShot(openShot)}
				/>
			)}
			<ConfirmModal
				isOpen={confirmShot !== null}
				title="Delete this screenshot?"
				message={
					confirmShot
						? `The screenshot of ${confirmShot.title} at ${formatTimecode(confirmShot.position)} is removed for good.`
						: ""
				}
				confirmText="Delete"
				variant="danger"
				onConfirm={() => {
					if (confirmShot) remove.mutate(confirmShot);
					setConfirmShot(null);
				}}
				onCancel={() => setConfirmShot(null)}
			/>
		</div>
	);
}
