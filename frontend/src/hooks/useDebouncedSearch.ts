import { useCallback, useEffect, useRef, useState } from "react";

// How long typing has to pause before the search text is used.
export const SEARCH_DELAY_MS = 250;

export interface DebouncedSearch {
	// What the search box shows, updated with every key.
	searchText: string;
	// The trimmed text to search for, updated once typing pauses.
	searchTerm: string;
	changeSearchText: (nextText: string) => void;
}

// Search box state that settles after a typing pause, so a list is loaded once per search
// instead of once per key. onSettle runs in the same update as the new term, which lets a
// page number reset together with it.
export function useDebouncedSearch(onSettle: () => void): DebouncedSearch {
	const [searchText, setSearchText] = useState("");
	const [searchTerm, setSearchTerm] = useState("");
	const timerRef = useRef<number | null>(null);
	const settledRef = useRef("");
	const onSettleRef = useRef(onSettle);
	useEffect(() => {
		onSettleRef.current = onSettle;
	});

	useEffect(
		() => () => {
			if (timerRef.current !== null)
				window.clearTimeout(timerRef.current);
		},
		[],
	);

	const changeSearchText = useCallback((nextText: string) => {
		setSearchText(nextText);
		if (timerRef.current !== null) window.clearTimeout(timerRef.current);
		timerRef.current = window.setTimeout(() => {
			timerRef.current = null;
			const nextTerm = nextText.trim();
			if (nextTerm === settledRef.current) return;
			settledRef.current = nextTerm;
			setSearchTerm(nextTerm);
			onSettleRef.current();
		}, SEARCH_DELAY_MS);
	}, []);

	return { searchText, searchTerm, changeSearchText };
}
