"use client";

import {
	createContext,
	useCallback,
	useContext,
	useMemo,
	useState,
	useSyncExternalStore,
	ReactNode,
} from "react";
import { createLocalStorageStore } from "@/lib/localStorageStore";

interface SidebarContextType {
	collapsed: boolean;
	toggleCollapsed: () => void;
}

const SidebarContext = createContext<SidebarContextType>({
	collapsed: false,
	toggleCollapsed: () => {},
});

const sidebarStore = createLocalStorageStore<boolean>({
	key: "sidebarCollapsed",
	serverValue: false,
	parse: (raw) => raw === "true",
	serialize: (collapsed) => collapsed.toString(),
});

// A screen wide enough for the sidebar but short, such as a phone held sideways.
const SHORT_SCREEN_QUERY = "(min-width: 768px) and (max-height: 500px)";

function subscribeShortScreen(listener: () => void) {
	const query = window.matchMedia?.(SHORT_SCREEN_QUERY);
	query?.addEventListener("change", listener);
	return () => query?.removeEventListener("change", listener);
}

const isShortScreen = () =>
	window.matchMedia?.(SHORT_SCREEN_QUERY).matches ?? false;

export function SidebarProvider({ children }: { children: ReactNode }) {
	const saved = useSyncExternalStore(
		sidebarStore.subscribe,
		sidebarStore.getSnapshot,
		sidebarStore.getServerSnapshot,
	);
	const shortScreen = useSyncExternalStore(
		subscribeShortScreen,
		isShortScreen,
		() => false,
	);
	// A short screen starts with the sidebar collapsed, which leaves the page most of the
	// width. Opening it there lasts until the page reloads and leaves the saved choice alone.
	const [shortScreenCollapsed, setShortScreenCollapsed] = useState(true);
	const collapsed = shortScreen ? shortScreenCollapsed : saved;

	const toggleCollapsed = useCallback(() => {
		if (isShortScreen()) setShortScreenCollapsed((current) => !current);
		else sidebarStore.set(!sidebarStore.getSnapshot());
	}, []);

	const value = useMemo(
		() => ({ collapsed, toggleCollapsed }),
		[collapsed, toggleCollapsed],
	);

	return (
		<SidebarContext.Provider value={value}>
			{children}
		</SidebarContext.Provider>
	);
}

export function useSidebar() {
	return useContext(SidebarContext);
}
