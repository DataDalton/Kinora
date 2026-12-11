"use client";

import { useEffect } from "react";
import { startOfflineAgent } from "@/lib/offline/manager";
import { isOfflineStorageSupported } from "@/lib/offline/db";

// Keeps device downloads moving on every page: preparation on the server, saving through
// the service worker, licence renewals and progress made offline. Renders nothing.
export default function OfflineAgent() {
	useEffect(() => {
		if (!isOfflineStorageSupported()) return;
		return startOfflineAgent();
	}, []);
	return null;
}
