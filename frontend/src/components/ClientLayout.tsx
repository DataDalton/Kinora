"use client";

import { ReactNode, Suspense } from "react";
import dynamic from "next/dynamic";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { SidebarProvider, useSidebar } from "@/contexts/SidebarContext";
import { PermissionProvider } from "@/contexts/PermissionContext";
import { RealtimeProvider } from "@/contexts/RealtimeContext";
import { ToastProvider } from "@/components/toast/ToastProvider";
import MutationToasts from "@/components/toast/MutationToasts";
import Navigation from "@/components/Navigation";
import ServiceWorkerRegistrar from "@/components/ServiceWorkerRegistrar";
import TableCardLabels from "./TableCardLabels";
import BackClosesOverlays from "./BackClosesOverlays";
import PullToRefresh from "./PullToRefresh";
import OfflineAgent from "@/components/offline/OfflineAgent";
import {
	MusicPlayerProvider,
	useMusicPlayer,
} from "@/components/player/MusicPlayerContext";
import PartyInviteToasts from "@/components/party/PartyInviteToasts";

// The bar's code loads once something is queued, so pages without music skip it.
const MusicPlayerBar = dynamic(
	() => import("@/components/player/MusicPlayerBar"),
	{ ssr: false },
);

function MusicPlayerSlot() {
	const { current } = useMusicPlayer();
	return current ? <MusicPlayerBar /> : null;
}

// The login and register routes escape this margin with their own layout, so
// no route check is needed here. Reading the pathname would pull the page
// content out of the prerendered shell under Cache Components.
function MainContent({ children }: { children: ReactNode }) {
	const { collapsed } = useSidebar();

	return (
		<main
			className={`app-main flex-1 min-w-0 transition-all duration-300 mt-16 md:mt-0 ${collapsed ? "md:ml-20" : "md:ml-64"}`}
		>
			{children}
		</main>
	);
}

export function ClientLayout({ children }: { children: ReactNode }) {
	return (
		<ThemeProvider>
			<ServiceWorkerRegistrar />
			<TableCardLabels />
			<BackClosesOverlays />
			<OfflineAgent />
			<PermissionProvider>
				{/* Outside RealtimeProvider so server notifications can raise toasts. */}
				<ToastProvider>
					<MutationToasts />
					<RealtimeProvider>
						<PartyInviteToasts />
						<PullToRefresh />
						<SidebarProvider>
							{/* The music queue lives here so it keeps playing across pages. */}
							<MusicPlayerProvider>
								<div className="flex min-h-screen">
									<Suspense fallback={null}>
										<Navigation />
									</Suspense>
									<MainContent>{children}</MainContent>
								</div>
								<MusicPlayerSlot />
							</MusicPlayerProvider>
						</SidebarProvider>
					</RealtimeProvider>
				</ToastProvider>
			</PermissionProvider>
		</ThemeProvider>
	);
}
