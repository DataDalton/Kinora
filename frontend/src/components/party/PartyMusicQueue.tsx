"use client";

import {
	useCallback,
	useEffect,
	useMemo,
	useRef,
	useState,
	useSyncExternalStore,
	type FormEvent,
	type KeyboardEvent,
} from "react";
import {
	ArrowDown,
	ArrowUp,
	Check,
	Loader2,
	Music2,
	Plus,
	Search,
	SkipForward,
	X,
} from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import type { PartyRoom } from "@/lib/party/room";
import {
	decideSong,
	guestQueueClient,
	memberQueueClient,
	nowPlayingTrackOf,
	playNextSong,
	reorderQueue,
	setApprovalRequired,
	type PartyQueue,
	type PartyQueueEntry,
	type PartyQueueTrack,
} from "@/lib/party/musicQueue";
import { PARTY_INPUT_CLASS, PartySwitch } from "./PartyControls";
import { withCleanup } from "@/lib/withCleanup";

const ICON_BUTTON_CLASS =
	"p-1.5 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

function failure(cause: unknown): string {
	return apiErrorMessage(cause, "That did not work. Try again.");
}

// Moves a music party to its next song when the host's song ends. Media events do not
// bubble, so the end of the party player's song is caught on the way down to its element.
export function usePartySongEnd(
	room: PartyRoom | null,
	isMusicParty: boolean,
): void {
	useEffect(() => {
		if (!room || !isMusicParty || !room.isHost) return;
		const onEnded = (event: Event) => {
			if (!(event.target instanceof HTMLVideoElement)) return;
			if (!room.isHost) return;
			playNextSong(room.partyId).catch(() => {});
		};
		document.addEventListener("ended", onEnded, true);
		return () => document.removeEventListener("ended", onEnded, true);
	}, [room, isMusicParty]);
}

function TrackLine({ track }: { track: PartyQueueTrack | null }) {
	if (!track)
		return (
			<span className="flex-1 min-w-0 text-sm text-muted-foreground">
				A song that is no longer available
			</span>
		);
	return (
		<>
			{track.coverUrl ? (
				// eslint-disable-next-line @next/next/no-img-element -- Covers come from several hosts, some outside images.remotePatterns.
				<img
					src={track.coverUrl}
					alt=""
					className="w-10 h-10 rounded object-cover flex-shrink-0"
				/>
			) : (
				<div className="w-10 h-10 rounded bg-muted flex items-center justify-center flex-shrink-0">
					<Music2 className="w-4 h-4 text-muted-foreground" />
				</div>
			)}
			<span className="flex-1 min-w-0">
				<span className="block text-sm font-medium truncate">
					{track.title}
				</span>
				<span className="block text-xs text-muted-foreground truncate">
					{track.artistName}
				</span>
			</span>
		</>
	);
}

// The song queue tab of a music party. Everyone sees the playing song and what comes next,
// searches the library and adds songs. Guests and members remove their own songs. The host
// approves or rejects songs when approval is on, orders the queue and skips to the next song.
export default function PartyMusicQueue({
	room,
	guestToken,
}: {
	room: PartyRoom;
	guestToken?: string | null;
}) {
	const view = useSyncExternalStore(
		room.subscribe,
		room.getView,
		room.getView,
	);
	const isHost = view.me.isHost;
	const ended = view.ended !== null;
	const myMemberId = view.me.memberId;
	const client = useMemo(
		() =>
			guestToken
				? guestQueueClient(guestToken)
				: memberQueueClient(room.partyId),
		[guestToken, room.partyId],
	);
	const [queue, setQueue] = useState<PartyQueue | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [busy, setBusy] = useState(false);
	const [query, setQuery] = useState("");
	const [results, setResults] = useState<PartyQueueTrack[] | null>(null);
	const [searching, setSearching] = useState(false);
	const loadSeq = useRef(0);

	const load = useCallback((): Promise<void> => {
		const seq = ++loadSeq.current;
		return client.load().then(
			(loaded) => {
				if (seq === loadSeq.current) setQueue(loaded);
			},
			(cause) => {
				if (seq === loadSeq.current) setError(failure(cause));
			},
		);
	}, [client]);

	useEffect(() => {
		void load();
		// Each change arrives on the socket without the host's pending list, so the
		// viewer's own view is read again.
		return room.onMessage((message) => {
			if (message.type === "party_queue") void load();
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

	const search = async (event: FormEvent) => {
		event.preventDefault();
		const text = query.trim();
		if (!text) return;
		setSearching(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					setResults(await client.search(text));
				} catch (cause) {
					setError(failure(cause));
				}
			},
			() => {
				setSearching(false);
			},
		);
	};

	const upNext = queue?.queue ?? [];
	const move = (from: number, to: number) => {
		if (to < 0 || to >= upNext.length) return;
		const ids = upNext.map((entry) => entry.id);
		const [moved] = ids.splice(from, 1);
		ids.splice(to, 0, moved);
		void run(() => reorderQueue(room.partyId, ids));
	};
	const onRowKey = (event: KeyboardEvent<HTMLLIElement>, index: number) => {
		if (!isHost || !event.altKey) return;
		if (event.key === "ArrowUp") {
			event.preventDefault();
			move(index, index - 1);
		} else if (event.key === "ArrowDown") {
			event.preventDefault();
			move(index, index + 1);
		}
	};
	const canRemove = (entry: PartyQueueEntry) =>
		isHost || (myMemberId !== undefined && entry.memberId === myMemberId);
	const queuedIds = new Set(
		[...upNext, ...(queue?.pending ?? [])].map((entry) => entry.track?.id),
	);

	return (
		<div
			className="flex-1 flex flex-col gap-3 px-4 pb-4 overflow-y-auto"
			style={{ minHeight: 0 }}
		>
			{!queue && !error && (
				<div className="flex justify-center py-6">
					<Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />
				</div>
			)}
			{queue && (
				<>
					<section aria-label="Playing now" className="space-y-2">
						<p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
							Playing now
						</p>
						{queue.nowPlaying ? (
							<div className="flex items-center gap-2">
								<TrackLine track={queue.nowPlaying.track} />
							</div>
						) : (
							<p className="text-sm text-muted-foreground">
								The party plays its first song.
							</p>
						)}
						{isHost && (
							<button
								type="button"
								disabled={busy || ended || upNext.length === 0}
								onClick={() =>
									void run(() => playNextSong(room.partyId))
								}
								className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
							>
								<SkipForward className="w-4 h-4" />
								Play the next song
							</button>
						)}
					</section>

					{isHost && (
						<PartySwitch
							checked={queue.approvalRequired}
							disabled={busy || ended}
							onChange={(approvalRequired) =>
								void run(() =>
									setApprovalRequired(
										room.partyId,
										approvalRequired,
									),
								)
							}
							label="Approve songs first"
							description="Songs others add wait for you before they join the queue."
						/>
					)}

					{queue.pending.length > 0 && (
						<section
							aria-label="Waiting for approval"
							className="space-y-2"
						>
							<p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
								{isHost
									? "Waiting for you"
									: "Waiting for the host"}
							</p>
							<ul className="space-y-1">
								{queue.pending.map((entry) => (
									<li
										key={entry.id}
										className="flex items-center gap-2"
										aria-label={
											entry.track?.title ?? "Song"
										}
									>
										<TrackLine track={entry.track} />
										{isHost ? (
											<>
												<button
													type="button"
													disabled={busy}
													onClick={() =>
														void run(() =>
															decideSong(
																room.partyId,
																entry.id,
																"approve",
															),
														)
													}
													aria-label={`Approve ${entry.track?.title ?? "song"}`}
													className={`${ICON_BUTTON_CLASS} text-green-400`}
												>
													<Check className="w-4 h-4" />
												</button>
												<button
													type="button"
													disabled={busy}
													onClick={() =>
														void run(() =>
															decideSong(
																room.partyId,
																entry.id,
																"reject",
															),
														)
													}
													aria-label={`Reject ${entry.track?.title ?? "song"}`}
													className={`${ICON_BUTTON_CLASS} text-destructive`}
												>
													<X className="w-4 h-4" />
												</button>
											</>
										) : (
											<button
												type="button"
												disabled={busy}
												onClick={() =>
													void run(() =>
														client.remove(entry.id),
													)
												}
												aria-label={`Remove ${entry.track?.title ?? "song"}`}
												className={ICON_BUTTON_CLASS}
											>
												<X className="w-4 h-4" />
											</button>
										)}
									</li>
								))}
							</ul>
						</section>
					)}
					{!isHost && queue.pendingCount > queue.pending.length && (
						<p className="text-xs text-muted-foreground">
							{queue.pendingCount - queue.pending.length === 1
								? "1 song from others waits for the host."
								: `${queue.pendingCount - queue.pending.length} songs from others wait for the host.`}
						</p>
					)}

					<section aria-label="Up next" className="space-y-2">
						<p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
							Up next
						</p>
						{upNext.length === 0 ? (
							<p className="text-sm text-muted-foreground">
								Nothing queued. Add a song below.
							</p>
						) : (
							<ol className="space-y-1">
								{upNext.map((entry, index) => (
									<li
										key={entry.id}
										tabIndex={isHost ? 0 : undefined}
										onKeyDown={(event) =>
											onRowKey(event, index)
										}
										aria-label={
											entry.track?.title ?? "Song"
										}
										className="flex items-center gap-2 rounded-lg focus:outline-none focus:bg-accent"
									>
										<TrackLine track={entry.track} />
										{isHost && (
											<>
												<button
													type="button"
													disabled={
														busy || index === 0
													}
													onClick={() =>
														move(index, index - 1)
													}
													aria-label={`Move ${entry.track?.title ?? "song"} up`}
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
															upNext.length - 1
													}
													onClick={() =>
														move(index, index + 1)
													}
													aria-label={`Move ${entry.track?.title ?? "song"} down`}
													className={
														ICON_BUTTON_CLASS
													}
												>
													<ArrowDown className="w-4 h-4" />
												</button>
											</>
										)}
										{canRemove(entry) && (
											<button
												type="button"
												disabled={busy}
												onClick={() =>
													void run(() =>
														client.remove(entry.id),
													)
												}
												aria-label={`Remove ${entry.track?.title ?? "song"}`}
												className={ICON_BUTTON_CLASS}
											>
												<X className="w-4 h-4" />
											</button>
										)}
									</li>
								))}
							</ol>
						)}
					</section>
				</>
			)}

			{!ended && (
				<section aria-label="Add songs" className="space-y-2">
					<form onSubmit={search} className="flex gap-2">
						<input
							value={query}
							onChange={(event) => setQuery(event.target.value)}
							placeholder="Find a song to add"
							aria-label="Find a song to add"
							maxLength={200}
							className={PARTY_INPUT_CLASS}
						/>
						<button
							type="submit"
							disabled={searching || !query.trim()}
							aria-label="Search songs"
							className="p-2 rounded-lg bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
						>
							{searching ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Search className="w-4 h-4" />
							)}
						</button>
					</form>
					{results && results.length === 0 && (
						<p className="text-sm text-muted-foreground">
							No songs match.
						</p>
					)}
					{results && results.length > 0 && (
						<ul className="space-y-1" aria-label="Songs found">
							{results.map((track) => (
								<li
									key={track.id}
									className="flex items-center gap-2"
								>
									<TrackLine track={track} />
									<button
										type="button"
										disabled={
											busy || queuedIds.has(track.id)
										}
										onClick={() =>
											void run(() =>
												client.add([track.id]),
											)
										}
										aria-label={`Add ${track.title}`}
										title={
											queuedIds.has(track.id)
												? "Already in the queue"
												: "Add to the queue"
										}
										className={ICON_BUTTON_CLASS}
									>
										{queuedIds.has(track.id) ? (
											<Check className="w-4 h-4" />
										) : (
											<Plus className="w-4 h-4" />
										)}
									</button>
								</li>
							))}
						</ul>
					)}
				</section>
			)}

			{error && (
				<p role="alert" className="text-sm text-destructive">
					{error}
				</p>
			)}
		</div>
	);
}
