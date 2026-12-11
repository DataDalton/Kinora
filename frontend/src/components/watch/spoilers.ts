"use client";

import type { CSSProperties } from "react";
import { useActiveProfile } from "./useViewerProfiles";

// Blurs a still of an unwatched episode, scaled up a little so the blur reaches the edges.
export const SPOILER_IMAGE_STYLE: CSSProperties = {
	filter: "blur(18px)",
	transform: "scale(1.1)",
};

// True when the active profile hides stills and descriptions of episodes it has not watched.
export function useSpoilerFree(): boolean {
	const active = useActiveProfile();
	return active.data?.spoilerFree === true;
}
