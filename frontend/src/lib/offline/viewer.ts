// The profile watching on this device and its limits, kept in this browser so they hold while
// the server can't be reached. A kids profile sees only its own downloads. Bedtime and the
// daily watch time follow this device's clock, and time watched offline is counted here on top
// of what the server last knew.

import type { ViewerProfile } from "../api/watch";
import type { LocalDownload } from "./db";
import { licenceProfileId } from "./licence";

const VIEWER_KEY = "kinora.offline.viewer";
const WATCHED_KEY = "kinora.offline.watched";

export interface OfflineViewer {
	id: number;
	name: string;
	isKids: boolean;
	dailyMinutes: number | null;
	// Local times such as 20:30. Bedtime may run past midnight.
	bedtimeStart: string | null;
	bedtimeEnd: string | null;
	// Minutes the server had counted for the profile on day.
	minutesWatched: number;
	day: string;
}

interface OfflineWatched {
	profileId: number;
	day: string;
	seconds: number;
}

function dayOf(now: Date): string {
	return `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`;
}

function read<T>(key: string): T | null {
	try {
		const raw = localStorage.getItem(key);
		return raw ? (JSON.parse(raw) as T) : null;
	} catch {
		return null;
	}
}

function write(key: string, value: unknown): void {
	try {
		localStorage.setItem(key, JSON.stringify(value));
	} catch {
		// Without storage the limits hold only while the server can be reached.
	}
}

export function viewerFrom(
	profile: Pick<
		ViewerProfile,
		| "id"
		| "name"
		| "isKids"
		| "dailyMinutes"
		| "bedtimeStart"
		| "bedtimeEnd"
		| "minutesWatchedToday"
	>,
	now = new Date(),
): OfflineViewer {
	return {
		id: profile.id,
		name: profile.name,
		isKids: profile.isKids,
		dailyMinutes: profile.dailyMinutes,
		bedtimeStart: profile.bedtimeStart,
		bedtimeEnd: profile.bedtimeEnd,
		minutesWatched: profile.minutesWatchedToday ?? 0,
		day: dayOf(now),
	};
}

export function rememberViewer(viewer: OfflineViewer): void {
	write(VIEWER_KEY, viewer);
}

export function rememberedViewer(): OfflineViewer | null {
	return read<OfflineViewer>(VIEWER_KEY);
}

// The profile a download was made on, or null when neither the record nor its licence says.
export function profileOfDownload(download: LocalDownload): number | null {
	return download.profileId ?? licenceProfileId(download.licence);
}

// The downloads the viewer may see. A kids profile gets its own, every other profile all of
// the ones on the device.
export function downloadsFor(
	viewer: OfflineViewer | null,
	downloads: LocalDownload[],
): LocalDownload[] {
	if (!viewer?.isKids) return downloads;
	return downloads.filter(
		(download) => profileOfDownload(download) === viewer.id,
	);
}

export function countOfflineSeconds(
	profileId: number,
	seconds: number,
	now = new Date(),
): void {
	const stored = read<OfflineWatched>(WATCHED_KEY);
	const day = dayOf(now);
	const earlier =
		stored && stored.profileId === profileId && stored.day === day
			? stored.seconds
			: 0;
	write(WATCHED_KEY, { profileId, day, seconds: earlier + seconds });
}

function minutesOf(clock: string | null): number | null {
	const match = /^(\d{1,2}):(\d{2})/.exec(clock ?? "");
	return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

// Why the viewer may not watch a download now, or null.
export function offlineLimitReason(
	viewer: OfflineViewer | null,
	now = new Date(),
): string | null {
	if (!viewer) return null;
	const start = minutesOf(viewer.bedtimeStart);
	const end = minutesOf(viewer.bedtimeEnd);
	const minute = now.getHours() * 60 + now.getMinutes();
	if (start !== null && end !== null && start !== end) {
		const asleep =
			start < end
				? minute >= start && minute < end
				: minute >= start || minute < end;
		if (asleep)
			return `It is bedtime for ${viewer.name}. Watching opens again at ${viewer.bedtimeEnd!.slice(0, 5)}.`;
	}
	if (viewer.dailyMinutes === null) return null;
	const day = dayOf(now);
	const offline = read<OfflineWatched>(WATCHED_KEY);
	const seconds =
		(viewer.day === day ? viewer.minutesWatched * 60 : 0) +
		(offline && offline.profileId === viewer.id && offline.day === day
			? offline.seconds
			: 0);
	return seconds >= viewer.dailyMinutes * 60
		? `${viewer.name} has used up today's watch time. It resets at midnight.`
		: null;
}
