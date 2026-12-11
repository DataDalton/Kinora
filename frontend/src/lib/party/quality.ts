// The party's quality as the players use it. The host's quality choice is the party's, and
// everyone else plays at most that. Players speak in picture heights, the server in the
// PartyQuality strings, where null is the file's own quality.

import { QUALITY_HEIGHTS } from "@/lib/playback/labels";
import type { PartyQuality } from "./api";

export const PARTY_QUALITIES: readonly PartyQuality[] = [
	"480",
	"720",
	"1080",
	"1440",
	"2160",
];

// The party quality for a player's choice of height. Null, automatic and the original all
// map to null. A height between two party values maps to the lower one, and a height below
// the lowest maps to the lowest, since the server takes nothing smaller.
export function partyQualityOfHeight(
	height: number | null | undefined,
): PartyQuality | null {
	if (!height || !Number.isFinite(height)) return null;
	let found: PartyQuality = PARTY_QUALITIES[0];
	for (const quality of PARTY_QUALITIES) {
		if (Number(quality) <= height) found = quality;
	}
	return found;
}

export function heightOfPartyQuality(
	quality: PartyQuality | null | undefined,
): number | null {
	return quality ? Number(quality) : null;
}

// The heights a quality menu offers below the source, at most cap when one is set. A cap
// that is not one of the usual heights is offered too, so the menu can show it.
export function heightsWithin(
	sourceHeight: number | null,
	cap: number | null,
): number[] {
	const heights = new Set(QUALITY_HEIGHTS);
	if (cap !== null) heights.add(cap);
	return [...heights]
		.filter(
			(height) =>
				(sourceHeight === null || height < sourceHeight) &&
				(cap === null || height <= cap),
		)
		.sort((first, second) => second - first);
}

// Whether the original picture stays within cap.
export function originalWithin(
	sourceHeight: number | null,
	cap: number | null,
): boolean {
	return cap === null || (sourceHeight !== null && sourceHeight <= cap);
}

// The height a viewer plays after the host changed the party's quality to cap. A viewer who
// never picked a quality follows the party. A pick above the new cap comes down to it, and
// any other pick stays. picked is undefined when the viewer never picked, and null for the
// original picture, whose height is sourceHeight.
export function followedHeight(
	cap: number | null,
	picked: number | null | undefined,
	sourceHeight: number | null,
): number | null {
	if (picked === undefined) return cap;
	if (cap === null) return picked;
	const pickedHeight = picked ?? sourceHeight;
	if (pickedHeight === null || pickedHeight > cap) return cap;
	return picked;
}
