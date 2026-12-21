"use client";

import {
	useCallback,
	useEffect,
	useRef,
	useState,
	useSyncExternalStore,
} from "react";
import {
	ArrowDown,
	ArrowUp,
	Film,
	ListPlus,
	Loader2,
	Play,
	SkipForward,
	Trash2,
	X,
} from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import {
	clearPartyQueue,
	getPartyQueue,
	orderPartyQueue,
	playNextInParty,
	playQueued,
	queueEpisodes,
	removeQueued,
	type EpisodeScope,
	type PartyItemCard,
	type PartyQueueView,
} from "@/lib/party/api";
import type { PartyRoom } from "@/lib/party/room";
import { PARTY_FIELD_CLASS } from "./PartyControls";
import { withCleanup } from "@/lib/withCleanup";

const ICON_BUTTON_CLASS =
	"p-1.5 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
const SECTION_TITLE_CLASS =
	"text-xs font-semibold uppercase tracking-wider text-muted-foreground";

// The host's choices for queueing the episodes that follow.
export const EPISODE_CHOICES: Array<{
	value: string;
	label: string;
	scope: EpisodeScope | null;
	count: number | null;
}> = [
	{ value: "1", label: "The next episode", scope: null, count: 1 },
	{ value: "3", label: "The next 3 episodes", scope: null, count: 3 },
	{
		value: "season",
		label: "The rest of the season",
		scope: "season",
		count: null,
	},
	{
		value: "series",
		label: "The rest of the show",
		scope: "series",
		count: null,
	},
];

function failure(cause: unknown): string {
	return apiErrorMessage(cause, "That did not work. Try again.");
}

function ItemLine({ item }: { item: PartyItemCard | null }) {
	if (!item)
		return (
			<span className="flex-1 min-w-0 text-sm text-muted-foreground">
				A title that is no longer available
			</span>
		);
	return (
		<>
			{item.imageUrl ? (
				// eslint-disable-next-line @next/next/no-img-element -- Artwork comes from TMDB, outside images.remotePatterns.
				<img
					src={item.imageUrl}
					alt=""
					className="w-10 h-10 rounded object-cover flex-shrink-0"
				/>
			) : (
				<div className="w-10 h-10 rounded bg-muted flex items-center justify-center flex-shrink-0">
					<Film className="w-4 h-4 text-muted-foreground" />
				</div>
			)}
			<span className="flex-1 min-w-0">
				<span className="block text-sm font-medium truncate">
					{item.title}
				</span>
				{item.subtitle && (
					<span className="block text-xs text-muted-foreground truncate">
						{item.subtitle}
					</span>
				)}
			</span>
		</>
	);
}

// The queue tab of a party playing a movie or an episode. Everyone sees what plays now and
// next. The host queues the following episodes, orders and removes queued items, plays one
// now and moves the party to the next item.
export default function PartyVideoQueue({ room }: { room: PartyRoom }) {
	const view = useSyncExternalStore(
		room.subscribe,
		room.getView,
		room.getView,
	);
	const isHost = view.me.isHost;
	const ended = view.ended !== null;
	const isEpisode =
		view.party.mediaType === "episode" ||
		view.party.mediaType === "anime_episode";
	const [queue, setQueue] = useState<PartyQueueView | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [busy, setBusy] = useState(false);
	const [choice, setChoice] = useState("season");
	const loadSeq = useRef(0);

	const load = useCallback((): Promise<void> => {
		const seq = ++loadSeq.current;
		return getPartyQueue(room.partyId).then(
			(loaded) => {
				if (seq === loadSeq.current) setQueue(loaded);
			},
			(cause) => {
				if (seq === loadSeq.current) setError(failure(cause));
			},
		);
	}, [room.partyId]);

	useEffect(() => {
		void load();
		return room.onMessage((message) => {
			if (
				message.type === "party_queue" ||
				message.type === "party_moved"
			)
				void load();
		});
	}, [room, load]);

	const run = async (action: () => Promise<unknown>) => {
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					await action();
					await load();
				} catch (cause) {
					setError(failure(cause));
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	const entries = queue?.queue ?? [];
	const move = (from: number, to: number) => {
		if (to < 0 || to >= entries.length) return;
		const ids = entries.map((entry) => entry.id);
		const [moved] = ids.splice(from, 1);
		ids.splice(to, 0, moved);
		void run(() => orderPartyQueue(room.partyId, ids));
	};
	const picked =
		EPISODE_CHOICES.find((option) => option.value === choice) ??
		EPISODE_CHOICES[0];
	const lastQueued = entries[entries.length - 1];
	const canQueueEpisodes = lastQueued
		? lastQueued.mediaType === "episode" ||
			lastQueued.mediaType === "anime_episode"
		: isEpisode;

	return (
		<div
			className="flex-1 flex flex-col gap-3 px-4 pb-4 overflow-y-auto"
			style={{ minHeight: 0 }}
		>
			<section aria-label="Playing now" className="space-y-2">
				<p className={SECTION_TITLE_CLASS}>Playing now</p>
				<p className="text-sm font-medium">{view.party.title}</p>
			</section>

			{!queue && !error && (
				<div className="flex justify-center py-6">
					<Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />
				</div>
			)}

			{queue && (
				<section aria-label="Up next" className="space-y-2">
					<p className={SECTION_TITLE_CLASS}>Up next</p>
					{entries.length === 0 ? (
						queue.upNext ? (
							<div className="flex items-center gap-2">
								<ItemLine item={queue.upNext} />
							</div>
						) : (
							<p className="text-sm text-muted-foreground">
								Nothing queued.
							</p>
						)
					) : (
						<ol className="space-y-1">
							{entries.map((entry, index) => {
								const name = entry.item?.title ?? "item";
								return (
									<li
										key={entry.id}
										aria-label={name}
										className="flex items-center gap-2"
									>
										<ItemLine item={entry.item} />
										{isHost && (
											<>
												<button
													type="button"
													disabled={busy || ended}
													onClick={() =>
														void run(() =>
															playQueued(
																room.partyId,
																entry.id,
															),
														)
													}
													aria-label={`Play ${name} now`}
													title="Play now"
													className={
														ICON_BUTTON_CLASS
													}
												>
													<Play className="w-4 h-4" />
												</button>
												<button
													type="button"
													disabled={
														busy || index === 0
													}
													onClick={() =>
														move(index, index - 1)
													}
													aria-label={`Move ${name} up`}
													className={
														ICON_BUTTON_CLASS
													}
												>
													<ArrowUp className="w-4 h-4" />
												</button>
												<button
													type="button"
													disabled={
														busy ||
														index ===
															entries.length - 1
													}
													onClick={() =>
														move(index, index + 1)
													}
													aria-label={`Move ${name} down`}
													className={
														ICON_BUTTON_CLASS
													}
												>
													<ArrowDown className="w-4 h-4" />
												</button>
												<button
													type="button"
													disabled={busy}
													onClick={() =>
														void run(() =>
															removeQueued(
																room.partyId,
																entry.id,
															),
														)
													}
													aria-label={`Remove ${name}`}
													className={
														ICON_BUTTON_CLASS
													}
												>
													<X className="w-4 h-4" />
												</button>
											</>
										)}
									</li>
								);
							})}
						</ol>
					)}
				</section>
			)}

			{isHost && queue && !ended && (
				<section aria-label="Queue for the party" className="space-y-2">
					<button
						type="button"
						disabled={busy || !queue.upNext}
						onClick={() =>
							void run(() => playNextInParty(room.partyId))
						}
						className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
					>
						<SkipForward className="w-4 h-4" />
						Play the next one now
					</button>
					{canQueueEpisodes && (
						<div className="flex items-center gap-2">
							<div className="flex-1 min-w-0">
								<SelectDropdown
									value={choice}
									options={EPISODE_CHOICES.map((option) => ({
										value: option.value,
										label: option.label,
									}))}
									onChange={setChoice}
									ariaLabel="Episodes to queue"
									className={PARTY_FIELD_CLASS}
								/>
							</div>
							<button
								type="button"
								disabled={busy}
								onClick={() =>
									void run(() =>
										queueEpisodes(room.partyId, {
											scope: picked.scope,
											count: picked.count,
										}),
									)
								}
								aria-label="Queue these episodes"
								title="Queue these episodes"
								className="p-2 rounded-lg bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
							>
								<ListPlus className="w-4 h-4" />
							</button>
						</div>
					)}
					{entries.length > 0 && (
						<button
							type="button"
							disabled={busy}
							onClick={() =>
								void run(() => clearPartyQueue(room.partyId))
							}
							className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-muted text-sm font-medium hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
						>
							<Trash2 className="w-4 h-4" />
							Clear the queue
						</button>
					)}
					<p className="text-xs text-muted-foreground">
						To play another title, open it and choose Watch party,
						then play it in this party or add it to the queue.
					</p>
				</section>
			)}

			{error && <p className="text-sm text-destructive">{error}</p>}
		</div>
	);
}
