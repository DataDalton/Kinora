"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Loader2, Scissors } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	clipLinkUrl,
	CLIPS_QUERY_KEY,
	createClip,
	getClip,
	getClips,
	openClipLink,
	type Clip,
	type VideoMediaType,
} from "@/lib/api/playerExtras";
import { formatTimecode } from "@/lib/playback/time";

interface ClipPanelProps {
	mediaType: VideoMediaType;
	mediaId: number;
	fileId?: number;
	// The playback position when the panel opened.
	position: number;
	duration: number;
	onClose: () => void;
	open?: boolean;
}

// Lengths offered, in seconds, up to the server's longest clip.
const LENGTHS = [5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600];
const DEFAULT_LENGTH = 30;
// Hours the link made from the panel stays open.
const LINK_HOURS = 24;
const POLL_MS = 2000;

type Anchor = "ends" | "starts";

const ANCHOR_OPTIONS: SelectOption<Anchor>[] = [
	{ value: "ends", label: "Ends at this moment" },
	{ value: "starts", label: "Starts at this moment" },
];

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

function lengthLabel(seconds: number): string {
	if (seconds < 60) return `${seconds} seconds`;
	const minutes = seconds / 60;
	return minutes === 1 ? "1 minute" : `${minutes} minutes`;
}

// The span of a clip around the moment the panel opened, kept inside the video.
export function clipSpan(
	position: number,
	length: number,
	anchor: Anchor,
	duration: number,
): { start: number; duration: number } {
	const end = duration > 0 ? duration : Number.MAX_SAFE_INTEGER;
	let start = anchor === "ends" ? position - length : position;
	start = Math.max(0, Math.min(start, Math.max(0, end - length)));
	return { start, duration: Math.min(length, end - start) };
}

// Cuts a short clip of the moment playing. The server makes the MP4 in the background, and once
// it is ready it can be shared by link here or with other accounts on the Clips page.
export default function ClipPanel({
	mediaType,
	mediaId,
	fileId,
	position,
	duration,
	onClose,
	open = true,
}: ClipPanelProps) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const queryClient = useQueryClient();
	const limits = useQuery({ queryKey: CLIPS_QUERY_KEY, queryFn: getClips });
	const maxSeconds = limits.data?.maxSeconds ?? 60;
	const lengths = LENGTHS.filter((seconds) => seconds <= maxSeconds);
	if (!lengths.includes(maxSeconds)) lengths.push(maxSeconds);
	const [length, setLength] = useState(DEFAULT_LENGTH);
	const [anchor, setAnchor] = useState<Anchor>("ends");
	const [title, setTitle] = useState("");
	const [clip, setClip] = useState<Clip | null>(null);
	const [copied, setCopied] = useState(false);
	const chosenLength = Math.min(length, maxSeconds);
	const span = clipSpan(position, chosenLength, anchor, duration);

	const make = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			createClip({
				mediaType,
				mediaId,
				...(fileId !== undefined ? { fileId } : {}),
				start: span.start,
				duration: span.duration,
				title: title.trim() || null,
			}),
		onSuccess: (created) => {
			setClip(created);
			void queryClient.invalidateQueries({ queryKey: CLIPS_QUERY_KEY });
		},
	});
	const share = useMutation({
		mutationFn: (id: number) => openClipLink(id, LINK_HOURS),
		onSuccess: async (updated) => {
			setClip(updated);
			if (updated.link) {
				try {
					await navigator.clipboard?.writeText(
						clipLinkUrl(updated.link.path),
					);
					setCopied(true);
				} catch {
					setCopied(false);
				}
			}
		},
	});

	// Checks a clip being cut until it is ready or failed.
	const pendingId = clip && clip.status === "queued" ? clip.id : null;
	useEffect(() => {
		if (pendingId === null) return;
		const timer = window.setTimeout(() => {
			getClip(pendingId).then(setClip, () => {});
		}, POLL_MS);
		return () => window.clearTimeout(timer);
	}, [pendingId, clip]);

	const lengthOptions: SelectOption<number>[] = lengths.map((seconds) => ({
		value: seconds,
		label: lengthLabel(seconds),
	}));

	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				role="dialog"
				aria-label="Make a clip"
				className="absolute right-4 w-80 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-4 space-y-4"
				style={{
					bottom: "var(--player-menu-bottom, 96px)",
					maxHeight:
						"calc(100% - var(--player-menu-bottom, 96px) - 16px)",
					overflowY: "auto",
				}}
			>
				<p className="flex items-center gap-2 text-xs font-medium text-muted-foreground uppercase tracking-wider">
					<Scissors className="w-3 h-3" />
					Clip
				</p>
				{clip === null ? (
					<form
						className="space-y-3"
						onSubmit={(event) => {
							event.preventDefault();
							make.mutate();
						}}
					>
						<SelectDropdown
							value={chosenLength}
							options={lengthOptions}
							onChange={setLength}
							ariaLabel="Clip length"
							className={FIELD_CLASS}
						/>
						<SelectDropdown
							value={anchor}
							options={ANCHOR_OPTIONS}
							onChange={setAnchor}
							ariaLabel="Clip position"
							className={FIELD_CLASS}
						/>
						<input
							type="text"
							value={title}
							maxLength={200}
							onChange={(event) => setTitle(event.target.value)}
							placeholder="Title, optional"
							aria-label="Clip title"
							className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
						/>
						<p className="text-sm text-muted-foreground">
							{formatTimecode(span.start)} to{" "}
							{formatTimecode(span.start + span.duration)}
						</p>
						<button
							type="submit"
							disabled={make.isPending || span.duration < 1}
							className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
						>
							{make.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Scissors className="w-4 h-4" />
							)}
							Make clip
						</button>
						{make.isError && (
							<p
								className="text-sm text-destructive"
								role="alert"
							>
								{apiErrorMessage(
									make.error,
									"The clip could not be made.",
								)}
							</p>
						)}
					</form>
				) : clip.status === "queued" ? (
					<div className="flex items-center gap-3 text-sm">
						<Loader2 className="w-5 h-5 animate-spin" />
						<span>
							Cutting the clip, {Math.round(clip.progress * 100)}%
						</span>
					</div>
				) : clip.status === "failed" ? (
					<p className="text-sm text-destructive" role="alert">
						{clip.error ?? "The clip could not be cut."}
					</p>
				) : (
					<div className="space-y-3">
						<p className="flex items-center gap-2 text-sm">
							<Check className="w-4 h-4 text-primary" />
							The clip is ready.
						</p>
						<button
							type="button"
							onClick={() => share.mutate(clip.id)}
							disabled={share.isPending}
							className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
						>
							{share.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Copy className="w-4 h-4" />
							)}
							{copied
								? "Link copied"
								: "Copy a link for 24 hours"}
						</button>
						{clip.link && !copied && (
							<input
								type="text"
								readOnly
								value={clipLinkUrl(clip.link.path)}
								aria-label="Clip link"
								className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
								onFocus={(event) => event.target.select()}
							/>
						)}
						<Link
							href="/watch/clips"
							className="block text-center text-sm text-primary hover:underline"
						>
							Share with people on the Clips page
						</Link>
					</div>
				)}
			</div>
		</div>
	);
}
