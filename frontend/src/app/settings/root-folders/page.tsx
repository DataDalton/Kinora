"use client";

import RootFoldersSection from "@/components/settings/RootFoldersSection";

// Standalone page for the root folders, rendering the same section as the settings tab.
export default function RootFoldersPage() {
	return (
		<div className="min-h-screen bg-background">
			<RootFoldersSection />
		</div>
	);
}
