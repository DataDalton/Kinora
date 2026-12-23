// Reading a download licence on the device. The device can't check the signature, which
// only the server holds. It reads the times in the claims to decide when to ask for a new
// licence and whether the download may still play offline.

import type { LocalDownload } from "./db";

export interface LicenceTimes {
	// Epoch seconds after which playback is refused until a refresh succeeds.
	expiresAt: number;
	// Epoch seconds after which an online device asks for a new licence.
	refreshAfter: number;
}

interface LicenceClaims {
	exp?: unknown;
	refreshAfter?: unknown;
	p?: unknown;
}

function claimsOf(licence: string | null): LicenceClaims | null {
	const body = licence?.split(".")[0];
	if (!body) return null;
	try {
		const padded = body + "=".repeat((4 - (body.length % 4)) % 4);
		return JSON.parse(
			atob(padded.replace(/-/g, "+").replace(/_/g, "/")),
		) as LicenceClaims;
	} catch {
		return null;
	}
}

export function licenceTimes(licence: string | null): LicenceTimes | null {
	const claims = claimsOf(licence);
	if (typeof claims?.exp !== "number") return null;
	return {
		expiresAt: claims.exp,
		refreshAfter:
			typeof claims.refreshAfter === "number"
				? claims.refreshAfter
				: claims.exp,
	};
}

// The viewer profile a licence was given to.
export function licenceProfileId(licence: string | null): number | null {
	const profileId = claimsOf(licence)?.p;
	return typeof profileId === "number" ? profileId : null;
}

export function nowSeconds(): number {
	return Date.now() / 1000;
}

export type PlayRefusal =
	| { kind: "notStored" }
	| { kind: "refused"; message: string }
	| { kind: "expired" };

// Why a download can't play now, or null when it can.
export function playRefusal(
	download: LocalDownload,
	now = nowSeconds(),
): PlayRefusal | null {
	if (download.refusal) return { kind: "refused", message: download.refusal };
	if (download.state !== "stored") return { kind: "notStored" };
	const times = licenceTimes(download.licence);
	if (!times || now >= times.expiresAt) return { kind: "expired" };
	return null;
}

// Whether a refused licence can still be granted later. Signing in again or getting the
// permission back does that. A download removed from the device list stays refused.
export function canRecover(download: LocalDownload): boolean {
	return (
		!!download.refusal &&
		!!download.licence &&
		download.refusalReason !== "removed" &&
		download.refusalReason !== "invalid"
	);
}

export function needsRefresh(
	download: LocalDownload,
	now = nowSeconds(),
): boolean {
	if (!download.licence || download.refusal) return false;
	const times = licenceTimes(download.licence);
	return !times || now >= times.refreshAfter;
}

export const EXPIRED_MESSAGE =
	"This download has been offline too long. Connect to the server once to keep playing it.";
