"use client";

import { useEffect, useState } from "react";
import { AlertCircle, ArrowLeft, KeyRound, Loader2, Users } from "lucide-react";
import VideoPlayer from "@/components/player/VideoPlayer";
import { useRealtime } from "@/contexts/RealtimeContext";
import { apiErrorMessage } from "@/lib/apiError";
import type { PlaybackNextItem } from "@/lib/api/playback";
import {
	getParty,
	getPartyQueue,
	joinParty,
	leaveParty,
	playNextInParty,
	type PartySnapshot,
	type PartySummary,
	type PartyView,
} from "@/lib/party/api";
import { PartyRoom } from "@/lib/party/room";
import HostLeaveModal from "./HostLeaveModal";
import { PinInput } from "./PartyControls";
import { usePartySongEnd } from "./PartyMusicQueue";
import { usePartyView } from "./PartyPanel";
import { withCleanup } from "@/lib/withCleanup";

const CARD_CLASS =
	"max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 space-y-4";

// The player route of a party member or host. Joins the party first, asking for the PIN
// when the party has one, then plays the party's item in step with the others, and the next
// item whenever the party moves on.
export default function PartyPlayRoute({
	partyId,
	onExit,
}: {
	partyId: number;
	onExit: () => void;
}) {
	const [snapshot, setSnapshot] = useState<PartySnapshot | null>(null);
	const [summary, setSummary] = useState<PartySummary | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [pin, setPin] = useState("");
	const [joining, setJoining] = useState(false);

	useEffect(() => {
		let active = true;
		getParty(partyId).then(
			(found) => {
				if (!active) return;
				if (found.me) setSnapshot(found as PartySnapshot);
				else setSummary(found.party as PartySummary);
			},
			(cause) =>
				active &&
				setError(
					apiErrorMessage(
						cause,
						"This watch party could not be opened.",
					),
				),
		);
		return () => {
			active = false;
		};
	}, [partyId]);

	const join = async () => {
		setJoining(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					setSnapshot(await joinParty(partyId, pin || undefined));
				} catch (cause) {
					setError(apiErrorMessage(cause, "Joining did not work."));
				}
			},
			() => {
				setJoining(false);
			},
		);
	};

	if (snapshot) {
		return <PartyPlayer snapshot={snapshot} onExit={onExit} />;
	}

	return (
		<div className="w-full h-full flex items-center justify-center p-6">
			<div className={CARD_CLASS}>
				{!summary && !error && (
					<div className="flex justify-center">
						<Loader2 className="w-8 h-8 animate-spin" />
					</div>
				)}
				{summary && (
					<>
						<div className="flex items-start gap-3">
							<Users className="w-6 h-6 text-primary shrink-0" />
							<div className="min-w-0">
								<h1 className="text-lg font-semibold">
									Join the watch party
								</h1>
								<p className="text-sm text-muted-foreground truncate">
									{summary.title} with {summary.hostName}
								</p>
							</div>
						</div>
						{summary.locked && (
							<p className="text-sm text-muted-foreground">
								The host locked this party. Only invited people
								can join.
							</p>
						)}
						{summary.hasPin && (
							<div className="flex items-center gap-2">
								<KeyRound className="w-4 h-4 text-muted-foreground shrink-0" />
								<PinInput
									value={pin}
									onChange={setPin}
									label="Party PIN"
									placeholder="PIN from the host"
									autoFocus
								/>
							</div>
						)}
					</>
				)}
				{error && (
					<p className="flex items-center gap-2 text-sm text-destructive">
						<AlertCircle className="w-4 h-4 shrink-0" />
						{error}
					</p>
				)}
				<div className="flex items-center gap-2 justify-end">
					<button
						onClick={onExit}
						className="flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer"
					>
						<ArrowLeft className="w-4 h-4" />
						Back
					</button>
					{summary && (
						<button
							onClick={() => void join()}
							disabled={joining}
							className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
						>
							{joining && (
								<Loader2 className="w-4 h-4 animate-spin" />
							)}
							Join
						</button>
					)}
				</div>
			</div>
		</div>
	);
}

function PartyPlayer({
	snapshot,
	onExit,
}: {
	snapshot: PartySnapshot;
	onExit: () => void;
}) {
	const realtime = useRealtime();
	const [room] = useState<PartyRoom | null>(() =>
		realtime ? new PartyRoom(snapshot, realtime) : null,
	);

	// Set while the host chooses how to leave, with the party's rule at that moment.
	const [hostLeaving, setHostLeaving] = useState<{
		endWhenHostLeaves: boolean;
	} | null>(null);

	useEffect(() => {
		if (!room) return;
		room.start();
		return () => room.stop();
	}, [room]);

	// The host chooses what happens to the party on the way out, unless it already ended.
	const exit = () => {
		if (snapshot.me.isHost) {
			const view = room?.getView();
			if (view && view.ended === null)
				setHostLeaving({
					endWhenHostLeaves:
						(view.party as PartyView).rules?.endWhenHostLeaves ??
						true,
				});
			else onExit();
			return;
		}
		void leaveParty(snapshot.party.id).catch(() => {});
		onExit();
	};

	if (!room) {
		const party = snapshot.party as PartySummary;
		return (
			<VideoPlayer
				mediaType={party.mediaType}
				mediaId={party.mediaId}
				onExit={exit}
				onNext={() => {}}
			/>
		);
	}
	return (
		<>
			<PartyItemPlayer room={room} onExit={exit} />
			{hostLeaving && (
				<HostLeaveModal
					partyId={room.partyId}
					endWhenHostLeaves={hostLeaving.endWhenHostLeaves}
					onStay={() => setHostLeaving(null)}
					onLeft={onExit}
				/>
			)}
		</>
	);
}

// The player of the item the party plays now. A player that may steer reports the end of the
// item and the server moves the party on. The host's next item card moves it on too, and
// every player swaps to the new item.
function PartyItemPlayer({
	room,
	onExit,
}: {
	room: PartyRoom;
	onExit: () => void;
}) {
	const view = usePartyView(room);
	const party = view.party as PartySummary;
	const itemKey = `${party.mediaType}:${party.mediaId}`;
	// Where the party is when this item's player starts, the party's position on joining and
	// the start of each item the party moves to.
	const [start, setStart] = useState(() => ({
		key: itemKey,
		position: room.currentPosition(),
	}));
	if (start.key !== itemKey)
		setStart({ key: itemKey, position: room.currentPosition() });
	const upNext = usePartyUpNext(room, itemKey);
	usePartySongEnd(room, party.mediaType === "track");

	const playNext = () => {
		// The end of the item was already reported, which moves the party on by itself.
		if (!room.isHost || room.reportedFinished(itemKey)) return;
		playNextInParty(room.partyId).catch(() => {});
	};

	return (
		<VideoPlayer
			key={itemKey}
			mediaType={party.mediaType}
			mediaId={party.mediaId}
			startOverride={start.position}
			onExit={onExit}
			onNext={playNext}
			nextOverride={upNext}
			party={room}
		/>
	);
}

// What the party plays after its item, for the host's next item card. Read again whenever the
// queue changes or the party moves.
function usePartyUpNext(
	room: PartyRoom,
	itemKey: string,
): PlaybackNextItem | null {
	const [found, setFound] = useState<{
		key: string;
		next: PlaybackNextItem | null;
	} | null>(null);
	const [version, setVersion] = useState(0);
	useEffect(
		() =>
			room.onMessage((message) => {
				if (message.type === "party_queue")
					setVersion((count) => count + 1);
			}),
		[room],
	);
	useEffect(() => {
		if (!room.isHost) return;
		let active = true;
		getPartyQueue(room.partyId).then(
			(queue) => {
				if (!active) return;
				const card = queue.upNext;
				setFound({
					key: itemKey,
					next: card
						? {
								mediaType: card.mediaType,
								mediaId: card.mediaId,
								title: [card.title, card.subtitle]
									.filter(Boolean)
									.join(" "),
								imageUrl: card.imageUrl ?? null,
							}
						: null,
				});
			},
			() => {},
		);
		return () => {
			active = false;
		};
	}, [room, itemKey, version]);
	return found?.key === itemKey ? found.next : null;
}
