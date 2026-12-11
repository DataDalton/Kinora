import axios from "axios";
import api from "../api";
import type { SubtitleStyle } from "./subtitles";

// Lucide icon names a profile avatar can use, in the order the backend accepts them.
export const PROFILE_AVATARS = [
	"user",
	"smile",
	"star",
	"heart",
	"cat",
	"dog",
	"rabbit",
	"bird",
	"fish",
	"rocket",
	"ghost",
	"crown",
	"gamepad-2",
	"music",
	"sun",
	"moon",
	"flower",
	"zap",
] as const;

export type ProfileAvatar = (typeof PROFILE_AVATARS)[number];

export const MAX_PROFILES = 8;
export const DEFAULT_KIDS_MAX_AGE = 12;
export const PIN_MIN_LENGTH = 4;
export const PIN_MAX_LENGTH = 8;

export const PROFILES_QUERY_KEY = ["viewer-profiles"];
export const ACTIVE_PROFILE_QUERY_KEY = ["viewer-profiles", "active"];

// A viewer profile of the signed-in account.
export interface ViewerProfile {
	id: number;
	name: string;
	avatar: ProfileAvatar | string;
	// Hex color such as #3b82f6.
	color: string;
	hasPin: boolean;
	isKids: boolean;
	// Highest age rating a kids profile may watch.
	maxAge: number | null;
	dailyMinutes: number | null;
	// Local times such as 20:30. Bedtime may run past midnight.
	bedtimeStart: string | null;
	bedtimeEnd: string | null;
	autoplayNext: boolean;
	// Skip settings and the still watching count. Older servers leave them out.
	autoSkipIntro?: boolean;
	autoSkipCredits?: boolean;
	stillWatchingAfter?: number;
	startInWatchMode: boolean;
	// ISO 639 language codes used when a play request names no track.
	audioLanguage: string | null;
	subtitleLanguage: string | null;
	// How text subtitles look for this profile. Older servers leave it out.
	subtitleStyle?: SubtitleStyle | null;
	// The oldest profile, used by sign-ins that have not chosen one.
	isDefault: boolean;
	// The profile this sign-in watches as.
	active: boolean;
	createdAt: string | null;
	updatedAt: string | null;
}

export interface ActiveProfile extends ViewerProfile {
	// True when this sign-in picked the profile, false when it falls back to the default one.
	chosen: boolean;
	profileCount: number;
	minutesWatchedToday: number;
	// Plain reason playback can't start now, such as bedtime, or null.
	blockedReason: string | null;
}

export interface ProfileSettings {
	avatar?: ProfileAvatar;
	color?: string;
	isKids?: boolean;
	maxAge?: number | null;
	dailyMinutes?: number | null;
	bedtimeStart?: string | null;
	bedtimeEnd?: string | null;
	autoplayNext?: boolean;
	autoSkipIntro?: boolean;
	autoSkipCredits?: boolean;
	stillWatchingAfter?: number;
	startInWatchMode?: boolean;
	audioLanguage?: string | null;
	subtitleLanguage?: string | null;
	subtitleStyle?: SubtitleStyle;
}

export interface ProfileCreate extends ProfileSettings {
	name: string;
	pin?: string;
}

export interface ProfileUpdate extends ProfileSettings {
	name?: string;
	// A new PIN, or null to remove it. Changing or removing an existing PIN needs
	// currentPin or the account password.
	pin?: string | null;
	currentPin?: string;
	password?: string;
}

// True when the value is a PIN the backend accepts.
export function isValidPin(pin: string): boolean {
	return new RegExp(`^[0-9]{${PIN_MIN_LENGTH},${PIN_MAX_LENGTH}}$`).test(pin);
}

export async function listProfiles(): Promise<ViewerProfile[]> {
	const response = await api.get("/profiles");
	return response.data ?? [];
}

export async function getActiveProfile(): Promise<ActiveProfile> {
	const response = await api.get("/profiles/active");
	return response.data;
}

export async function createProfile(
	profile: ProfileCreate,
): Promise<ViewerProfile> {
	const response = await api.post("/profiles", profile);
	return response.data;
}

export async function updateProfile(
	profileId: number,
	changes: ProfileUpdate,
): Promise<ViewerProfile> {
	const response = await api.patch(`/profiles/${profileId}`, changes);
	return response.data;
}

// Deletes a profile with its watch progress. The last profile of an account stays.
export async function deleteProfile(profileId: number): Promise<void> {
	await api.delete(`/profiles/${profileId}`);
}

// Makes this sign-in watch as the profile. A profile with a PIN needs it.
export async function selectProfile(
	profileId: number,
	pin?: string,
): Promise<ViewerProfile> {
	const response = await api.post(
		`/profiles/${profileId}/select`,
		pin ? { pin } : {},
	);
	return response.data;
}

// A plain message for a failed profile request, with the wait after too many wrong PINs.
export function describeProfileError(error: unknown): string {
	if (axios.isAxiosError(error)) {
		const status = error.response?.status;
		const detail = (error.response?.data as { detail?: unknown })?.detail;
		if (typeof detail === "string") return detail;
		if (status === 429) {
			const seconds = Number(error.response?.headers?.["retry-after"]);
			if (Number.isFinite(seconds) && seconds > 0)
				return `Too many wrong PINs. Try again in ${Math.ceil(seconds / 60)} minutes.`;
			return "Too many wrong PINs. Try again later.";
		}
		if (status === 403) return "The PIN is wrong.";
		if (!error.response)
			return "The server could not be reached. Check the connection and try again.";
	}
	return "The profile could not be saved.";
}
