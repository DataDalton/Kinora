"use client";

import {
	useCallback,
	useEffect,
	useRef,
	useState,
	useSyncExternalStore,
} from "react";
import { updateParty, type PartyQuality } from "@/lib/party/api";
import {
	followedHeight,
	heightOfPartyQuality,
	partyQualityOfHeight,
} from "@/lib/party/quality";
import type { PartyRoom, PartyRoomView } from "@/lib/party/room";

function noSubscription(): () => void {
	return () => {};
}

function qualityOf(view: PartyRoomView): PartyQuality | null {
	return (view.party as { quality?: PartyQuality | null }).quality ?? null;
}

export interface PartyQualityControl {
	// The height the player's first stream asks for, or null for the file's own.
	startHeight: number | null;
	// The tallest height the quality menu offers, or null when nothing caps it.
	capHeight: number | null;
	// Records a choice made in the player's quality menu. Null is automatic or the original.
	noteChoice: (height: number | null) => void;
}

// The quality of a player in a watch party. The host's quality choice becomes the party's,
// saved on the server whenever it changes. Everyone else starts at the party's quality and may
// pick lower but never higher. When the host changes it, a viewer who never picked follows,
// and a viewer whose pick is now above it comes down to it. Outside a party it does nothing.
export function usePartyQuality(
	room: PartyRoom | null,
	{
		chosenHeight,
		sourceHeight,
		applyHeight,
	}: {
		// The height the player plays now, null for automatic or the original.
		chosenHeight: number | null;
		// The height of the file's own picture, when known.
		sourceHeight: number | null;
		// Starts a stream at another height, null for the original.
		applyHeight: (height: number | null) => void;
	},
): PartyQualityControl {
	const quality = useSyncExternalStore(
		room ? room.subscribe : noSubscription,
		() => (room ? qualityOf(room.getView()) : null),
		() => (room ? qualityOf(room.getView()) : null),
	);
	const isHost = room?.isHost ?? false;
	const capHeight = room && !isHost ? heightOfPartyQuality(quality) : null;
	const [startHeight] = useState<number | null>(() => {
		if (!room) return null;
		if (isHost) return heightOfPartyQuality(quality);
		return followedHeight(capHeight, room.qualityPick, null);
	});

	// The effect below reads the latest of these without running again when they change.
	const latest = useRef({ chosenHeight, sourceHeight, applyHeight });
	useEffect(() => {
		latest.current = { chosenHeight, sourceHeight, applyHeight };
	});

	const seenQuality = useRef(quality);
	useEffect(() => {
		if (seenQuality.current === quality) return;
		seenQuality.current = quality;
		if (!room || room.isHost) return;
		const current = latest.current;
		const target = followedHeight(
			heightOfPartyQuality(quality),
			room.qualityPick,
			current.sourceHeight,
		);
		if (room.qualityPick !== undefined) room.qualityPick = target;
		if (target !== current.chosenHeight) current.applyHeight(target);
	}, [room, quality]);

	const noteChoice = useCallback(
		(height: number | null) => {
			if (!room) return;
			if (!room.isHost) {
				room.qualityPick = height;
				return;
			}
			const next = partyQualityOfHeight(height);
			if (next === qualityOf(room.getView())) return;
			updateParty(room.partyId, { quality: next }).catch(() => {});
		},
		[room],
	);

	return { startHeight, capHeight, noteChoice };
}
