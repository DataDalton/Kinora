"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { usePermissions } from "@/contexts/PermissionContext";

// Older links to the parties page. Accounts that open Settings go to its Watch Parties
// section, every other viewer to the parties page of Watch mode.
export default function PartiesRedirectPage() {
	const router = useRouter();
	const { hasAnyPermission, loading } = usePermissions();

	useEffect(() => {
		if (loading) return;
		const opensSettings = hasAnyPermission(
			"system.admin",
			"system.settings",
			"system.users",
			"system.logs",
		);
		router.replace(
			opensSettings
				? "/settings?section=watch-parties"
				: "/watch/parties",
		);
	}, [hasAnyPermission, loading, router]);

	return <div className="min-h-screen" />;
}
