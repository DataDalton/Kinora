"use client";

import FolderHealthSection from "@/components/settings/FolderHealthSection";

// Standalone page for the folder health dashboard, rendering the same section as the settings tab.
export default function HealthDashboardPage() {
	return (
		<div className="min-h-screen bg-background">
			<FolderHealthSection />
		</div>
	);
}
