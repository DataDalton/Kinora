"use client";

import { Suspense, useEffect, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import { AlertCircle, KeyRound, Loader2, Users } from "lucide-react";
import GuestPlayer from "@/components/party/GuestPlayer";
import { PARTY_INPUT_CLASS, PinInput } from "@/components/party/PartyControls";
import { apiErrorMessage } from "@/lib/apiError";
import {
	guestLeave,
	guestSnapshot,
	joinAsGuest,
	previewInvite,
	type GuestInvitePreview,
	type PartySnapshot,
} from "@/lib/party/api";
import { withCleanup } from "@/lib/withCleanup";

const CARD_CLASS =
	"max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 space-y-4";

// The guest token is kept for this tab only, so a reload stays in the party and closing the
// tab forgets it.
function storageKey(invite: string): string {
	return `kinora.partyGuest.${invite}`;
}

function readStored(invite: string): string | null {
	try {
		return sessionStorage.getItem(storageKey(invite));
	} catch {
		return null;
	}
}

function store(invite: string, token: string | null): void {
	try {
		if (token) sessionStorage.setItem(storageKey(invite), token);
		else sessionStorage.removeItem(storageKey(invite));
	} catch {
		// Private modes without storage keep the token in memory only.
	}
}

// The page a guest opens from a party link or QR code. A name, the PIN when the party has one,
// and then the party's player. Nothing else of the server is reachable from here.
export default function PartyGuestPage() {
	return (
		<Suspense
			fallback={
				<div className="w-full h-full flex items-center justify-center">
					<Loader2 className="w-12 h-12 text-white animate-spin" />
				</div>
			}
		>
			<PartyGuestRoute />
		</Suspense>
	);
}

function PartyGuestRoute() {
	const params = useParams();
	const invite = String(params.token ?? "");
	const [preview, setPreview] = useState<GuestInvitePreview | null>(null);
	const [joined, setJoined] = useState<{
		snapshot: PartySnapshot;
		token: string;
	} | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [name, setName] = useState("");
	const [pin, setPin] = useState("");
	const [busy, setBusy] = useState(false);
	const [left, setLeft] = useState(false);

	useEffect(() => {
		let active = true;
		const stored = readStored(invite);
		const resume = stored
			? guestSnapshot(stored).then(
					(snapshot) => {
						if (active) setJoined({ snapshot, token: stored });
						return true;
					},
					() => {
						store(invite, null);
						return false;
					},
				)
			: Promise.resolve(false);
		void resume.then((resumed) => {
			if (resumed || !active) return;
			previewInvite(invite).then(
				(found) => active && setPreview(found),
				(cause) =>
					active &&
					setError(
						apiErrorMessage(
							cause,
							"This watch party link is not valid.",
						),
					),
			);
		});
		return () => {
			active = false;
		};
	}, [invite]);

	const join = async (event: FormEvent) => {
		event.preventDefault();
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const answer = await joinAsGuest(
						invite,
						name,
						pin || undefined,
					);
					store(invite, answer.guestToken);
					setJoined({ snapshot: answer, token: answer.guestToken });
				} catch (cause) {
					setError(apiErrorMessage(cause, "Joining did not work."));
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	const leave = () => {
		if (joined) void guestLeave(joined.token).catch(() => {});
		store(invite, null);
		setJoined(null);
		setLeft(true);
	};

	if (joined) {
		return (
			<GuestPlayer
				snapshot={joined.snapshot}
				guestToken={joined.token}
				onLeave={leave}
			/>
		);
	}

	const closedReason = left
		? "You left the watch party."
		: preview?.ended
			? (preview.endedReason ?? "This watch party is over.")
			: preview && !preview.guestsAllowed
				? "This watch party is for members only."
				: preview?.locked
					? "The host locked this watch party."
					: preview?.full
						? "This watch party has no room for more guests."
						: null;

	return (
		<div className="w-full h-full flex items-center justify-center p-6 overflow-auto">
			<div className={CARD_CLASS}>
				<div className="flex items-start gap-3">
					<Users className="w-6 h-6 text-primary shrink-0" />
					<div className="min-w-0">
						<h1 className="text-lg font-semibold">Watch party</h1>
						{preview && (
							<p className="text-sm text-muted-foreground">
								{preview.party.title} with{" "}
								{preview.party.hostName}
							</p>
						)}
					</div>
				</div>
				{!preview && !error && (
					<div className="flex justify-center">
						<Loader2 className="w-8 h-8 animate-spin" />
					</div>
				)}
				{closedReason && (
					<p className="text-sm text-muted-foreground">
						{closedReason}
					</p>
				)}
				{preview && !closedReason && (
					<form onSubmit={join} className="space-y-3">
						<label className="block space-y-1">
							<span className="text-sm">Your name</span>
							<input
								value={name}
								onChange={(event) =>
									setName(event.target.value.slice(0, 40))
								}
								autoFocus
								autoComplete="nickname"
								placeholder="The others see this"
								className={PARTY_INPUT_CLASS}
							/>
						</label>
						{preview.needsPin && (
							<label className="block space-y-1">
								<span className="flex items-center gap-2 text-sm">
									<KeyRound className="w-4 h-4" />
									PIN from the host
								</span>
								<PinInput
									value={pin}
									onChange={setPin}
									label="PIN"
								/>
							</label>
						)}
						<button
							type="submit"
							disabled={
								busy ||
								!name.trim() ||
								(preview.needsPin && !pin)
							}
							className="w-full flex items-center justify-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50"
						>
							{busy && (
								<Loader2 className="w-4 h-4 animate-spin" />
							)}
							Join
						</button>
						<p className="text-xs text-muted-foreground">
							You see only this title, and only while the party
							lasts.
						</p>
					</form>
				)}
				{error && (
					<p className="flex items-center gap-2 text-sm text-destructive">
						<AlertCircle className="w-4 h-4 shrink-0" />
						{error}
					</p>
				)}
			</div>
		</div>
	);
}
