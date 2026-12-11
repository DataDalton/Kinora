"use client";

import { useEffect, useRef, useState } from "react";
import { DoorOpen, Loader2 } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import { endParty, updateParty } from "@/lib/party/api";

const BUTTON_CLASS =
	"flex items-center justify-center gap-2 px-6 py-2 rounded-lg hover:opacity-90 cursor-pointer transition disabled:opacity-50";

// Asks the host leaving the party's player whether the party ends for everyone or keeps
// running without them. The choice that matches the party's When I leave rule has focus.
// Leaving it running turns that rule off, so the server does not end the party once the
// host is gone.
export default function HostLeaveModal({
	partyId,
	endWhenHostLeaves,
	onStay,
	onLeft,
}: {
	partyId: number;
	endWhenHostLeaves: boolean;
	onStay: () => void;
	// Runs once the choice is saved, to leave the player.
	onLeft: () => void;
}) {
	// The choice being saved, which shows a spinner.
	const [saving, setSaving] = useState<"end" | "keep" | null>(null);
	const busy = saving !== null;
	const [error, setError] = useState<string | null>(null);
	const endRef = useRef<HTMLButtonElement>(null);
	const keepRef = useRef<HTMLButtonElement>(null);
	const backdrop = useModalDismiss({
		onClose: onStay,
		closeOnOutsideClick: true,
		disabled: busy,
	});

	useEffect(() => {
		(endWhenHostLeaves ? endRef : keepRef).current?.focus();
	}, [endWhenHostLeaves]);

	const run = async (
		choice: "end" | "keep",
		action: () => Promise<unknown>,
	) => {
		setSaving(choice);
		setError(null);
		try {
			await action();
			onLeft();
		} catch (cause) {
			setError(apiErrorMessage(cause, "That did not work. Try again."));
			setSaving(null);
		}
	};

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Leave the watch party"
				className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6"
			>
				<div className="flex items-start gap-4 mb-4">
					<div className="p-2 rounded-full bg-destructive/20">
						<DoorOpen className="w-6 h-6 text-destructive" />
					</div>
					<div className="flex-1">
						<h2 className="text-xl font-bold mb-2">
							Leave the watch party
						</h2>
						<p className="text-muted-foreground">
							Ending the party sends everyone out and guest links
							stop working. Leaving it running lets the others
							keep watching without you.
						</p>
					</div>
				</div>
				{error && <p className="text-sm text-destructive">{error}</p>}
				<div className="flex flex-wrap gap-3 justify-end pt-4">
					<button
						onClick={onStay}
						disabled={busy}
						className={`${BUTTON_CLASS} bg-muted text-foreground`}
					>
						Stay
					</button>
					<button
						ref={keepRef}
						onClick={() =>
							void run("keep", () =>
								endWhenHostLeaves
									? updateParty(partyId, {
											endWhenHostLeaves: false,
										})
									: Promise.resolve(),
							)
						}
						disabled={busy}
						className={`${BUTTON_CLASS} bg-primary text-primary-foreground`}
					>
						{saving === "keep" && (
							<Loader2 className="w-4 h-4 animate-spin" />
						)}
						Leave it running
					</button>
					<button
						ref={endRef}
						onClick={() => void run("end", () => endParty(partyId))}
						disabled={busy}
						className={`${BUTTON_CLASS} bg-destructive text-destructive-foreground`}
					>
						{saving === "end" && (
							<Loader2 className="w-4 h-4 animate-spin" />
						)}
						End the party
					</button>
				</div>
			</div>
		</div>
	);
}
