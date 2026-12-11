"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useActiveProfile } from "./useViewerProfiles";

// Keeps the sort and filters of a browse page for each viewer profile on this device, so each
// person finds the page the way they left it.

const STORAGE_PREFIX = "kinora.watch.browse";

function storageKey(profileId: number | null, page: string): string {
	return `${STORAGE_PREFIX}.${profileId ?? "none"}.${page}`;
}

function readStored<T extends object>(key: string, defaults: T): T {
	if (typeof window === "undefined") return defaults;
	try {
		const raw = window.localStorage.getItem(key);
		if (!raw) return defaults;
		const stored = JSON.parse(raw);
		if (!stored || typeof stored !== "object") return defaults;
		// Only keys the page knows are taken, so a stored value from an older page shape is dropped.
		const merged = { ...defaults };
		for (const name of Object.keys(defaults) as (keyof T)[]) {
			if (name in stored) merged[name] = stored[name];
		}
		return merged;
	} catch {
		return defaults;
	}
}

// Settings an address names, such as ?genre=Action from a home row. keys are the query
// parameters read, and read turns them into changes, or null when none apply.
export interface BrowseLink<T> {
	keys: readonly string[];
	read: (params: URLSearchParams) => Partial<T> | null;
}

export function useBrowseSettings<T extends object>(
	page: string,
	defaults: T,
	link?: BrowseLink<T>,
): [T, (changes: Partial<T>) => void] {
	const activeProfile = useActiveProfile();
	const profileId = activeProfile.data?.id ?? null;
	const key = storageKey(profileId, page);
	const [settings, setSettings] = useState<T>(() =>
		readStored(key, defaults),
	);
	const [loadedKey, setLoadedKey] = useState(key);

	// Reads the stored settings again when the profile changes, during render so the page
	// never shows one profile's filters with another's results.
	if (loadedKey !== key) {
		setLoadedKey(key);
		setSettings(readStored(key, defaults));
	}

	const update = useCallback(
		(changes: Partial<T>) => {
			setSettings((current) => {
				const next = { ...current, ...changes };
				try {
					window.localStorage.setItem(key, JSON.stringify(next));
				} catch {
					// Private windows can refuse storage. The page still works for this visit.
				}
				return next;
			});
		},
		[key],
	);

	// Applies the address's settings once the profile is known, so they land on that profile's
	// stored settings, then drops them from the address so a reload keeps later changes.
	const linkRef = useRef(link);
	const linkRead = useRef(false);
	const profileKnown = !activeProfile.isPending;
	useEffect(() => {
		const current = linkRef.current;
		if (!current || linkRead.current || !profileKnown) return;
		linkRead.current = true;
		const url = new URL(window.location.href);
		if (!current.keys.some((name) => url.searchParams.has(name))) return;
		const changes = current.read(url.searchParams);
		for (const name of current.keys) url.searchParams.delete(name);
		window.history.replaceState(
			null,
			"",
			`${url.pathname}${url.search}${url.hash}`,
		);
		if (changes) update(changes);
	}, [profileKnown, update]);

	return [settings, update];
}
