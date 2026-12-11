"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useRealtime } from "@/contexts/RealtimeContext";
import { useToast } from "@/components/toast/ToastProvider";
import type { PartySummary } from "@/lib/party/api";

// Shows a toast with a Join button when the host of a watch party invites this account.
export default function PartyInviteToasts() {
	const realtime = useRealtime();
	const toast = useToast();
	const router = useRouter();

	useEffect(() => {
		if (!realtime) return;
		return realtime.subscribe((message) => {
			if (message.type !== "party_invite") return;
			const party = message.party as PartySummary | undefined;
			if (!party) return;
			const from =
				typeof message.from === "string"
					? message.from
					: party.hostName;
			toast.info(`${from} invited you to a watch party`, {
				description: party.title,
				persistent: true,
				sound: true,
				actions: [
					{
						label: "Join",
						primary: true,
						onClick: () =>
							router.push(
								`/play/${party.mediaType}/${party.mediaId}?party=${party.id}`,
							),
					},
				],
			});
		});
	}, [realtime, toast, router]);

	return null;
}
