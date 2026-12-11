"use client";

import { useEffect, useState } from "react";
import { DoorOpen, ListPlus, Loader2, Play, Users, X } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import type { PlaybackMediaType } from "@/lib/api/playback";
import {
	createParty,
	listParties,
	moveParty,
	queueItems,
	type PartyListEntry,
	type PartyQuality,
	type PartySnapshot,
} from "@/lib/party/api";
import {
	isValidPin,
	PARTY_FIELD_CLASS,
	PartySection,
	PartySwitch,
	PinInput,
	WhenILeaveDropdown,
} from "./PartyControls";
import { EPISODE_CHOICES } from "./PartyVideoQueue";

const NO_QUEUE = "none";
const QUEUE_OPTIONS = [
	{ value: NO_QUEUE, label: "Only this episode" },
	...EPISODE_CHOICES.map((option) => ({
		value: option.value,
		label: `Then ${option.label.charAt(0).toLowerCase()}${option.label.slice(1)}`,
	})),
];

// The host's choices for a new watch party of the item playing now, with the episodes to
// queue after it. A host who already runs a party can play the item in it or queue it there.
// The party's quality is the one the host's player plays, which nobody else goes above.
export default function PartyStartDialog({
	mediaType,
	mediaId,
	title,
	getPosition,
	quality = null,
	onClose,
	onStarted,
}: {
	mediaType: PlaybackMediaType;
	mediaId: number;
	title: string;
	getPosition: () => number;
	// The quality the host's player plays now. Null is the file's own.
	quality?: PartyQuality | null;
	onClose: () => void;
	onStarted: (snapshot: PartySnapshot) => void;
}) {
	const [allowGuests, setAllowGuests] = useState(true);
	const [guestControl, setGuestControl] = useState(false);
	const [endWhenHostLeaves, setEndWhenHostLeaves] = useState(true);
	const [pin, setPin] = useState("");
	const [queueChoice, setQueueChoice] = useState(NO_QUEUE);
	const [starting, setStarting] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [hosted, setHosted] = useState<PartyListEntry[]>([]);
	const [queuedIn, setQueuedIn] = useState<number | null>(null);
	const isEpisode = mediaType === "episode" || mediaType === "anime_episode";

	useEffect(() => {
		let active = true;
		listParties().then(
			(found) =>
				active &&
				setHosted(found.parties.filter((party) => party.isHost)),
			() => {},
		);
		return () => {
			active = false;
		};
	}, []);

	const playInParty = async (partyId: number) => {
		setStarting(true);
		setError(null);
		try {
			onStarted(await moveParty(partyId, { mediaType, mediaId }));
		} catch (cause) {
			setError(apiErrorMessage(cause, "The party could not move here."));
			setStarting(false);
		}
	};

	const addToParty = async (partyId: number) => {
		setStarting(true);
		setError(null);
		try {
			await queueItems(partyId, [{ mediaType, mediaId }]);
			setQueuedIn(partyId);
		} catch (cause) {
			setError(apiErrorMessage(cause, "This could not be queued."));
		} finally {
			setStarting(false);
		}
	};
	const backdrop = useModalDismiss({
		onClose,
		disabled: starting,
		closeOnOutsideClick: true,
	});

	const start = async () => {
		setStarting(true);
		setError(null);
		try {
			const snapshot = await createParty({
				mediaType,
				mediaId,
				allowGuests,
				guestControl,
				quality,
				endWhenHostLeaves,
				pin: pin ? pin : null,
				position: Math.max(0, getPosition()),
				...queueFields(queueChoice),
			});
			onStarted(snapshot);
		} catch (cause) {
			setError(
				apiErrorMessage(cause, "The watch party could not start."),
			);
			setStarting(false);
		}
	};

	const pinProblem = pin !== "" && !isValidPin(pin);

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Start a watch party"
				className="bg-card text-card-foreground rounded-xl max-w-md w-full border border-border shadow-2xl p-6 space-y-5 overflow-y-auto"
				style={{ maxHeight: "90vh" }}
			>
				<div className="flex items-start gap-3">
					<Users className="w-6 h-6 text-primary shrink-0" />
					<div className="flex-1 min-w-0">
						<h2 className="text-lg font-semibold">
							Start a watch party
						</h2>
						<p className="text-sm text-muted-foreground truncate">
							{title}
						</p>
					</div>
					<button
						onClick={onClose}
						disabled={starting}
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				{hosted.length > 0 && (
					<PartySection title="Your watch party">
						{hosted.map((party) => (
							<div key={party.id} className="space-y-2">
								<p className="text-sm text-muted-foreground truncate">
									Playing {party.title}
								</p>
								<div className="flex gap-2">
									<button
										onClick={() =>
											void playInParty(party.id)
										}
										disabled={starting}
										className="flex-1 flex items-center justify-center gap-2 px-3 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition text-sm font-medium cursor-pointer disabled:opacity-50"
									>
										<Play className="w-4 h-4" />
										Play it there
									</button>
									<button
										onClick={() =>
											void addToParty(party.id)
										}
										disabled={
											starting || queuedIn === party.id
										}
										className="flex-1 flex items-center justify-center gap-2 px-3 py-2 bg-muted rounded-lg hover:bg-muted/80 transition text-sm font-medium cursor-pointer disabled:opacity-50"
									>
										<ListPlus className="w-4 h-4" />
										{queuedIn === party.id
											? "In its queue"
											: "Add to its queue"}
									</button>
								</div>
							</div>
						))}
					</PartySection>
				)}
				<p className="text-sm text-muted-foreground">
					Everyone plays on their own device in step with you. People
					with accounts join from the party list or an invite. Guests
					join with the link or QR code and only see what the party
					plays.
				</p>
				{isEpisode && (
					<PartySection title="Queue">
						<SelectDropdown
							value={queueChoice}
							options={QUEUE_OPTIONS}
							onChange={setQueueChoice}
							ariaLabel="Episodes to queue"
							className={PARTY_FIELD_CLASS}
						/>
					</PartySection>
				)}
				<PartySection title="Guests">
					<PartySwitch
						checked={allowGuests}
						onChange={setAllowGuests}
						label="Let guests without accounts join"
					/>
					<PartySwitch
						checked={guestControl}
						onChange={setGuestControl}
						disabled={!allowGuests}
						label="Guests may pause and seek"
						description="Otherwise guests only watch."
					/>
				</PartySection>
				<PartySection
					title="When I leave"
					icon={<DoorOpen className="w-3 h-3" />}
				>
					<WhenILeaveDropdown
						endWhenHostLeaves={endWhenHostLeaves}
						onChange={setEndWhenHostLeaves}
					/>
				</PartySection>
				<PartySection title="PIN">
					<PinInput
						value={pin}
						onChange={setPin}
						label="Party PIN"
						placeholder="Optional, 4 to 8 digits"
					/>
					{pinProblem && (
						<p className="text-xs text-destructive">
							A PIN has 4 to 8 digits.
						</p>
					)}
				</PartySection>
				{error && <p className="text-sm text-destructive">{error}</p>}
				<div className="flex justify-end gap-3">
					<button
						onClick={onClose}
						disabled={starting}
						className="px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer disabled:opacity-50"
					>
						Cancel
					</button>
					<button
						onClick={() => void start()}
						disabled={starting || pinProblem}
						className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
					>
						{starting && (
							<Loader2 className="w-4 h-4 animate-spin" />
						)}
						Start party
					</button>
				</div>
			</div>
		</div>
	);
}

// The queue fields of a new party for the host's choice of following episodes.
export function queueFields(choice: string): {
	queueEpisodes: "season" | "series" | null;
	queueCount: number | null;
} {
	const option = EPISODE_CHOICES.find((entry) => entry.value === choice);
	return {
		queueEpisodes: option?.scope ?? null,
		queueCount: option?.count ?? null,
	};
}
