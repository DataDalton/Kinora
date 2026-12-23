"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Clock,
	Compass,
	Copy,
	Link2,
	Link2Off,
	Loader2,
	Play,
	Scissors,
	Trash2,
	TriangleAlert,
	UserPlus,
	UserRound,
	Users,
	X,
} from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import {
	clipLinkUrl,
	CLIPS_QUERY_KEY,
	closeClipLink,
	deleteClip,
	getClipPeople,
	getClips,
	openClipLink,
	shareClip,
	unshareClip,
	type Clip,
} from "@/lib/api/playerExtras";
import { watchImageUrl } from "@/lib/api/watch";
import { formatTimecode } from "@/lib/playback/time";
import { MomentImage, useFrameLinks } from "./MomentImage";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageHeader,
	WatchPageMessage,
	WatchSectionHeading,
	WatchStatChip,
	watchDropdownClass,
	watchIconButton,
	watchSmallButton,
} from "./WatchPageParts";

// Hours a link stays open, offered when a link is made.
const LINK_HOURS: SelectOption<number>[] = [
	{ value: 1, label: "Open for 1 hour" },
	{ value: 24, label: "Open for 1 day" },
	{ value: 72, label: "Open for 3 days" },
	{ value: 168, label: "Open for 1 week" },
];
// A clip being cut is checked again after this many milliseconds.
const POLL_MS = 3000;
// Value of the share menu before a person is picked.
const NOBODY = 0;

const actionClass = watchSmallButton;
const dropdownClass = watchDropdownClass;

function clipHeading(clip: Clip): string {
	return clip.title ?? clip.itemTitle ?? "Clip";
}

function clipSource(clip: Clip): string {
	const item = clip.showTitle
		? [clip.showTitle, clip.episodeCode, clip.itemTitle]
				.filter(Boolean)
				.join(" · ")
		: (clip.itemTitle ?? "");
	return `${item} · ${formatTimecode(clip.start)} · ${Math.round(clip.duration)} seconds`;
}

function expiresLabel(iso: string): string {
	const date = new Date(iso);
	return Number.isNaN(date.getTime())
		? ""
		: date.toLocaleString(undefined, {
				dateStyle: "medium",
				timeStyle: "short",
			});
}

function ClipCard({
	clip,
	frame,
}: {
	clip: Clip;
	frame: string | null | undefined;
}) {
	const queryClient = useQueryClient();
	const [playing, setPlaying] = useState(false);
	// A muted loop of the clip plays over the artwork while the card holds the pointer or focus.
	const [preview, setPreview] = useState(false);
	const [hours, setHours] = useState(24);
	const [copied, setCopied] = useState(false);
	const [confirmDelete, setConfirmDelete] = useState(false);
	const refresh = () =>
		void queryClient.invalidateQueries({ queryKey: CLIPS_QUERY_KEY });
	const people = useQuery({
		queryKey: [...CLIPS_QUERY_KEY, "people"],
		queryFn: getClipPeople,
		enabled: clip.mine && clip.status === "ready",
		staleTime: 5 * 60_000,
	});
	const link = useMutation({
		meta: { inlineError: true },
		mutationFn: () => openClipLink(clip.id, hours),
		onSuccess: async (updated) => {
			refresh();
			if (!updated.link) return;
			try {
				await navigator.clipboard?.writeText(
					clipLinkUrl(updated.link.path),
				);
				setCopied(true);
			} catch {
				setCopied(false);
			}
		},
	});
	const endLink = useMutation({
		meta: { inlineError: true },
		mutationFn: () => closeClipLink(clip.id),
		onSuccess: () => {
			setCopied(false);
			refresh();
		},
	});
	const share = useMutation({
		meta: { inlineError: true },
		mutationFn: (userId: number) => shareClip(clip.id, userId),
		onSuccess: refresh,
	});
	const unshare = useMutation({
		meta: { inlineError: true },
		mutationFn: (userId: number) => unshareClip(clip.id, userId),
		onSuccess: refresh,
	});
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => deleteClip(clip.id),
		onSuccess: refresh,
	});
	const error =
		link.error ??
		endLink.error ??
		share.error ??
		unshare.error ??
		remove.error;
	const sharedIds = new Set(clip.sharedWith.map((person) => person.id));
	const shareOptions: SelectOption<number>[] = [
		{ value: NOBODY, label: "Share with someone" },
		...(people.data ?? [])
			.filter((person) => !sharedIds.has(person.id))
			.map((person) => ({ value: person.id, label: person.username })),
	];
	const image = watchImageUrl(clip.imagePath, "w780");
	const canPreview = Boolean(clip.fileUrl) && !playing;

	return (
		<li className="flex flex-col rounded-2xl overflow-hidden border border-border bg-card">
			<div
				className="relative bg-muted"
				style={{ aspectRatio: "16 / 9" }}
				onMouseEnter={() => canPreview && setPreview(true)}
				onMouseLeave={() => setPreview(false)}
			>
				{playing && clip.fileUrl ? (
					<video
						src={clip.fileUrl}
						controls
						autoPlay
						playsInline
						className="absolute inset-0 w-full h-full"
						style={{ backgroundColor: "#000" }}
					/>
				) : (
					<>
						<MomentImage
							still={image}
							frame={frame}
							icon={Scissors}
						/>
						{preview && clip.fileUrl && (
							<video
								src={clip.fileUrl}
								muted
								autoPlay
								loop
								playsInline
								className="absolute inset-0 w-full h-full object-cover"
								aria-hidden
							/>
						)}
						<div
							className="absolute inset-0 pointer-events-none"
							style={{
								background:
									"linear-gradient(to top, rgba(10, 10, 10, 0.75) 0%, rgba(10, 10, 10, 0) 45%)",
							}}
						/>
						{clip.fileUrl && (
							<button
								type="button"
								onClick={() => {
									setPreview(false);
									setPlaying(true);
								}}
								onFocus={() => setPreview(true)}
								onBlur={() => setPreview(false)}
								className="watch-focus absolute inset-0 flex items-center justify-center cursor-pointer"
								aria-label={`Play ${clipHeading(clip)}`}
							>
								<span className="p-3 rounded-full bg-black/60 text-white">
									<Play className="w-6 h-6" />
								</span>
							</button>
						)}
						{clip.status === "queued" && (
							<span className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/60 text-white text-sm font-medium">
								<Loader2 className="w-8 h-8 animate-spin" />
								Cutting, {Math.round(clip.progress * 100)}%
							</span>
						)}
						{clip.status === "failed" && (
							<span className="absolute top-2 left-2 inline-flex items-center gap-1.5 px-2 py-1 rounded-md bg-black/70 text-white text-xs font-semibold">
								<TriangleAlert className="w-3.5 h-3.5" />
								Not cut
							</span>
						)}
						<span className="absolute right-2 bottom-2 inline-flex items-center gap-1.5 px-2 py-1 rounded-md bg-black/70 text-white text-xs font-mono font-semibold pointer-events-none">
							<Clock className="w-3.5 h-3.5" />
							{formatTimecode(clip.duration)}
						</span>
					</>
				)}
			</div>
			<div className="flex-1 flex flex-col gap-3 p-4">
				<div className="min-w-0 space-y-1">
					<p className="font-semibold truncate">
						{clipHeading(clip)}
					</p>
					<p className="text-sm text-muted-foreground">
						{clipSource(clip)}
					</p>
					{!clip.mine && clip.owner && (
						<p className="inline-flex items-center gap-1.5 text-sm text-muted-foreground">
							<UserRound className="w-4 h-4" />
							Shared by {clip.owner}
						</p>
					)}
				</div>
				{clip.status === "queued" && (
					<p className="flex items-center gap-2 text-sm">
						<Loader2 className="w-4 h-4 animate-spin" />
						Cutting the clip, {Math.round(clip.progress * 100)}%
					</p>
				)}
				{clip.status === "failed" && (
					<p className="text-sm text-destructive">
						{clip.error ?? "The clip could not be cut."}
					</p>
				)}
				{clip.mine && clip.link && (
					<div className="space-y-1">
						<input
							type="text"
							readOnly
							value={clipLinkUrl(clip.link.path)}
							aria-label="Clip link"
							onFocus={(event) => event.target.select()}
							className="watch-focus w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
						/>
						<p className="text-sm text-muted-foreground">
							{copied ? "Copied. " : ""}Anyone with the link can
							play the clip until{" "}
							{expiresLabel(clip.link.expiresAt)}.
						</p>
					</div>
				)}
				{clip.mine && clip.sharedWith.length > 0 && (
					<div className="flex flex-wrap items-center gap-2">
						<Users className="w-4 h-4 text-muted-foreground" />
						{clip.sharedWith.map((person) => (
							<span
								key={person.id}
								className="inline-flex items-center gap-1 pl-3 pr-2 py-1 rounded-full bg-muted text-sm"
							>
								{person.username}
								<button
									type="button"
									onClick={() => unshare.mutate(person.id)}
									className="watch-focus p-1 rounded-full hover:bg-accent cursor-pointer"
									aria-label={`Stop sharing with ${person.username}`}
								>
									<X className="w-3 h-3" />
								</button>
							</span>
						))}
					</div>
				)}
				{clip.mine && (
					<div
						className="flex flex-col gap-2 pt-3 border-t border-border"
						style={{ marginTop: "auto" }}
					>
						{/* The delete button ends the first row, so it never wraps onto a row of its own. */}
						<div className="flex items-center gap-2 min-w-0">
							{clip.status === "ready" && (
								<>
									<div
										className="min-w-0"
										style={{ width: 170 }}
									>
										<SelectDropdown
											value={hours}
											options={LINK_HOURS}
											onChange={setHours}
											ariaLabel="How long the link stays open"
											className={dropdownClass}
										/>
									</div>
									<button
										type="button"
										onClick={() => link.mutate()}
										disabled={link.isPending}
										className={`${actionClass} flex-shrink-0`}
									>
										{clip.link ? (
											<Copy className="w-4 h-4" />
										) : (
											<Link2 className="w-4 h-4" />
										)}
										{clip.link ? "New link" : "Copy a link"}
									</button>
								</>
							)}
							<button
								type="button"
								onClick={() => setConfirmDelete(true)}
								disabled={remove.isPending}
								className={`${watchIconButton} ml-auto flex-shrink-0`}
								aria-label={`Delete the clip ${clipHeading(clip)}`}
								title="Delete"
							>
								<Trash2 className="w-4 h-4" />
							</button>
						</div>
						{clip.status === "ready" &&
							(clip.link || shareOptions.length > 1) && (
								<div className="flex flex-wrap items-center gap-2">
									{clip.link && (
										<button
											type="button"
											onClick={() => endLink.mutate()}
											disabled={endLink.isPending}
											className={actionClass}
										>
											<Link2Off className="w-4 h-4" />
											End the link
										</button>
									)}
									{shareOptions.length > 1 && (
										<div
											className="flex items-center gap-2"
											style={{ width: 210 }}
										>
											<UserPlus className="w-4 h-4 shrink-0 text-muted-foreground" />
											<SelectDropdown
												value={NOBODY}
												options={shareOptions}
												onChange={(userId) => {
													if (userId !== NOBODY)
														share.mutate(userId);
												}}
												ariaLabel="Share with someone"
												className={dropdownClass}
											/>
										</div>
									)}
								</div>
							)}
					</div>
				)}
				{error && (
					<p className="text-sm text-destructive" role="alert">
						{apiErrorMessage(
							error,
							"The clip could not be changed.",
						)}
					</p>
				)}
			</div>
			<ConfirmModal
				isOpen={confirmDelete}
				title={`Delete ${clipHeading(clip)}?`}
				message="The clip and its links stop working for everyone it was shared with."
				confirmText="Delete"
				variant="danger"
				onConfirm={() => {
					setConfirmDelete(false);
					remove.mutate();
				}}
				onCancel={() => setConfirmDelete(false)}
			/>
		</li>
	);
}

const CLIP_GRID_STYLE = {
	gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 380px), 1fr))",
};

function ClipGrid({ clips }: { clips: Clip[] }) {
	const frameLinks = useFrameLinks(
		clips.map((clip) => ({
			mediaType: clip.mediaType,
			mediaId: clip.mediaId,
			at: clip.start,
		})),
	);
	return (
		<ul className="grid gap-5" style={CLIP_GRID_STYLE}>
			{clips.map((clip, index) => (
				<ClipCard key={clip.id} clip={clip} frame={frameLinks[index]} />
			))}
		</ul>
	);
}

// The account's clips and the clips others shared with it.
export default function WatchClips() {
	const query = useQuery({
		queryKey: CLIPS_QUERY_KEY,
		queryFn: getClips,
		refetchInterval: (current) =>
			current.state.data?.mine.some((clip) => clip.status === "queued")
				? POLL_MS
				: false,
	});
	const data = query.data;
	const mineText = data?.canCreate
		? `Cut a clip of up to ${data.maxSeconds} seconds from the player with the scissors button.`
		: "Your account can't make clips. Clips others share with you show below.";
	const sharedText = "Nobody shared a clip with you yet.";
	const bothEmpty =
		data !== undefined &&
		data.mine.length === 0 &&
		data.shared.length === 0;

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<WatchPageHeader
				icon={Scissors}
				title="Clips"
				description="Short moments cut from the player, to keep or share."
			>
				{data && !bothEmpty && (
					<>
						<WatchStatChip icon={Scissors}>
							{data.mine.length === 1
								? "1 of yours"
								: `${data.mine.length} of yours`}
						</WatchStatChip>
						<WatchStatChip icon={Users}>
							{`${data.shared.length} shared with you`}
						</WatchStatChip>
					</>
				)}
			</WatchPageHeader>
			{query.isPending ? (
				<WatchPageMessage>
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				</WatchPageMessage>
			) : query.isError || !data ? (
				<WatchPageMessage>
					<p className="text-lg text-destructive" role="alert">
						{apiErrorMessage(
							query.error,
							"The clips could not be read.",
						)}
					</p>
				</WatchPageMessage>
			) : bothEmpty ? (
				<WatchEmptyState
					icon={Scissors}
					title="No clips yet"
					text="Clips you cut and clips others share with you collect here."
					actions={[
						{ href: "/watch", label: "Browse", icon: Compass },
					]}
				>
					<ul
						className="grid gap-4 mt-6 w-full text-left"
						style={{
							maxWidth: 760,
							gridTemplateColumns:
								"repeat(auto-fit, minmax(min(100%, 280px), 1fr))",
						}}
					>
						<li className="flex gap-4 p-5 rounded-2xl border border-border bg-card">
							<Scissors className="w-6 h-6 flex-shrink-0 text-primary" />
							<div className="space-y-1">
								<p className="font-semibold">Your clips</p>
								<p className="text-sm text-muted-foreground">
									{data.canCreate
										? mineText
										: "Your account can't make clips."}
								</p>
							</div>
						</li>
						<li className="flex gap-4 p-5 rounded-2xl border border-border bg-card">
							<Users className="w-6 h-6 flex-shrink-0 text-primary" />
							<div className="space-y-1">
								<p className="font-semibold">Shared with you</p>
								<p className="text-sm text-muted-foreground">
									{sharedText}
								</p>
							</div>
						</li>
					</ul>
				</WatchEmptyState>
			) : (
				<div className="space-y-10">
					<section aria-label="Your clips">
						<WatchSectionHeading
							id="clips-mine"
							icon={Scissors}
							title="Your clips"
							count={data.mine.length}
						/>
						{data.mine.length === 0 ? (
							<WatchEmptyState
								compact
								icon={Scissors}
								title="No clips of yours yet"
								text={mineText}
							/>
						) : (
							<ClipGrid clips={data.mine} />
						)}
					</section>
					<section aria-label="Shared with you">
						<WatchSectionHeading
							id="clips-shared"
							icon={Users}
							title="Shared with you"
							count={data.shared.length}
						/>
						{data.shared.length === 0 ? (
							<WatchEmptyState
								compact
								icon={Users}
								title="Nothing shared yet"
								text={sharedText}
							/>
						) : (
							<ClipGrid clips={data.shared} />
						)}
					</section>
				</div>
			)}
		</div>
	);
}
