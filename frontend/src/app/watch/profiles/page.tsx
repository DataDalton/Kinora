"use client";

import dynamic from "next/dynamic";
import { Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import ProfilePicker from "@/components/watch/ProfilePicker";
import { useActiveProfile } from "@/components/watch/useViewerProfiles";

// Managing profiles is a separate step from choosing one, so its code loads then.
const ProfileManager = dynamic(
	() => import("@/components/watch/ProfileManager"),
	{ ssr: false },
);

function ProfilesRoute() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const { data: active } = useActiveProfile();
	// A kids profile can switch profiles but cannot change them.
	const managing =
		searchParams.get("manage") === "1" && active?.isKids !== true;

	if (managing) {
		return (
			<div style={{ padding: "96px var(--watch-gutter) 48px" }}>
				<ProfileManager
					onDone={() => router.replace("/watch/profiles")}
				/>
			</div>
		);
	}
	return (
		<div className="flex" style={{ minHeight: "100vh", paddingTop: 64 }}>
			<ProfilePicker
				onChosen={() => router.push("/watch")}
				onManage={
					active?.isKids
						? undefined
						: () => router.push("/watch/profiles?manage=1")
				}
			/>
		</div>
	);
}

export default function WatchProfilesPage() {
	return (
		<Suspense fallback={null}>
			<ProfilesRoute />
		</Suspense>
	);
}
