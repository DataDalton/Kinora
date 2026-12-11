"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { usePermissions } from "@/contexts/PermissionContext";

// Older links to the TV app page. Administrators go to its section in Settings, every
// other viewer to the TV app page of Watch mode.
export default function TvAppRedirectPage() {
	const router = useRouter();
	const { hasPermission, loading } = usePermissions();

	useEffect(() => {
		if (loading) return;
		router.replace(
			hasPermission("system.admin")
				? "/settings?section=tv-app"
				: "/watch/tv-app",
		);
	}, [hasPermission, loading, router]);

	return <div className="min-h-screen" />;
}
