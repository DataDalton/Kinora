"use client";

import dynamic from "next/dynamic";
import { useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useSpatialNavigation } from "@/hooks/useSpatialNavigation";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import WatchMusicStrip from "./WatchMusicStrip";
import WatchStyles from "./WatchStyles";
import WatchTopBar from "./WatchTopBar";
import { useActiveProfile, useNeedsProfileChoice } from "./useViewerProfiles";

// The picker shows only while the session has no profile chosen, so its code loads then.
const ProfilePicker = dynamic(() => import("./ProfilePicker"), { ssr: false });

// The Watch mode frame. Draws the top bar, asks who is watching when the session has
// not chosen a profile, and turns on arrow key navigation for remotes.
export default function WatchShell({ children }: { children: ReactNode }) {
	const pathname = usePathname() ?? "/watch";
	const router = useRouter();
	const { data: profile } = useActiveProfile();
	const { loading, needsChoice } = useNeedsProfileChoice();
	const [choiceMade, setChoiceMade] = useState(false);
	const musicPlayer = useMusicPlayer();
	const onProfilesPage = pathname.startsWith("/watch/profiles");
	const showPicker = needsChoice && !choiceMade && !onProfilesPage;

	const containerRef = useSpatialNavigation({
		onBack: () => {
			if (pathname === "/watch") return;
			if (window.history.length > 1) router.back();
			else router.push("/watch");
		},
	});

	return (
		<div
			ref={containerRef}
			data-watch-root
			className="min-h-full"
			style={{
				paddingTop: "var(--safe-top)",
				paddingBottom: musicPlayer.current ? 96 : 0,
			}}
		>
			<WatchStyles />
			{loading ? (
				<div
					className="flex items-center justify-center"
					style={{ minHeight: "100vh" }}
				>
					<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
				</div>
			) : showPicker ? (
				<div style={{ minHeight: "100vh" }} className="flex">
					<ProfilePicker
						onChosen={() => setChoiceMade(true)}
						onManage={
							profile?.isKids
								? undefined
								: () => router.push("/watch/profiles?manage=1")
						}
					/>
				</div>
			) : (
				<>
					<WatchTopBar
						pathname={pathname}
						profile={profile ?? null}
					/>
					<main>{children}</main>
				</>
			)}
			<WatchMusicStrip />
		</div>
	);
}
