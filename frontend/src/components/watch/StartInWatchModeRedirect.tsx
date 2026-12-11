"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useActiveProfile } from "./useViewerProfiles";

// Marks this tab as having opened the app once, so the redirect only runs on the first
// visit to the dashboard and Back to Manage stays on the dashboard.
const OPENED_KEY = "kinora.watch.startRedirectDone";

export function leaveWatchMode(): void {
	try {
		sessionStorage.setItem(OPENED_KEY, "1");
	} catch {
		// Without storage the redirect can run again, which only reopens Watch mode.
	}
}

function alreadyOpened(): boolean {
	try {
		return sessionStorage.getItem(OPENED_KEY) !== null;
	} catch {
		return false;
	}
}

// Rendered by the dashboard. Sends the first dashboard visit of a tab to Watch mode
// when the active profile has start in Watch mode turned on, or is a kids profile.
export default function StartInWatchModeRedirect() {
	const router = useRouter();
	const { data: profile } = useActiveProfile();

	useEffect(() => {
		if (!profile) return;
		if (profile.isKids) {
			router.replace("/watch");
			return;
		}
		if (alreadyOpened()) return;
		leaveWatchMode();
		if (profile.startInWatchMode) router.replace("/watch");
	}, [profile, router]);

	return null;
}
