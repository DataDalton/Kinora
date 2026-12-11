const STORAGE_KEY = "kinora.player.stats";

// Whether the stats overlay was left open in this browser.
export function readStatsSetting(): boolean {
	try {
		return localStorage.getItem(STORAGE_KEY) === "1";
	} catch {
		return false;
	}
}

export function storeStatsSetting(open: boolean): void {
	try {
		if (open) localStorage.setItem(STORAGE_KEY, "1");
		else localStorage.removeItem(STORAGE_KEY);
	} catch {
		// Without storage the overlay stays open for this page only.
	}
}
