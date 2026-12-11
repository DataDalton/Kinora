"use client";

import { useSyncExternalStore } from "react";

// Components reading the query string, told when replaceAddressSearch changes it.
const searchListeners = new Set<() => void>();

function subscribe(listener: () => void) {
	searchListeners.add(listener);
	return () => {
		searchListeners.delete(listener);
	};
}

const getSnapshot = () => window.location.search;
const getServerSnapshot = () => "";

// The query string of the page address. It reads as empty during the server render and
// hydration, so the prerendered page and the first client render agree, then as the address.
export function useAddressSearch(): string {
	return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

// Replaces the query string of the page address without a navigation, keeping the path and
// hash, and re-renders every component reading it through useAddressSearch.
export function replaceAddressSearch(search: string) {
	window.history.replaceState(
		window.history.state,
		"",
		`${window.location.pathname}${search}${window.location.hash}`,
	);
	for (const listener of searchListeners) listener();
}
