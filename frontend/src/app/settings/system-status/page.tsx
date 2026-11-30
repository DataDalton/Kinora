"use client";

import SystemStatusSection from "@/components/settings/SystemStatusSection";

// Standalone page for the system status, rendering the same section as the settings tab.
export default function SystemStatusPage() {
	return (
		<div className="min-h-screen bg-background">
			<SystemStatusSection />
		</div>
	);
}
