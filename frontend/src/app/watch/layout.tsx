import { ReactNode, Suspense } from "react";
import WatchShell from "@/components/watch/WatchShell";
import { ShellCover } from "@/lib/shellCover";

// Covers the app chrome and the mobile navigation with the Watch mode screen, the same
// way the player route does. Toasts sit above it. The cover is the screen's scroll container,
// which the top bar watches through data-watch-scroll.
export default function WatchLayout({ children }: { children: ReactNode }) {
	return (
		<div
			data-watch-scroll
			className="fixed inset-0 z-[60] overflow-y-auto overflow-x-hidden bg-background text-foreground"
		>
			<ShellCover />
			<Suspense fallback={null}>
				<WatchShell>{children}</WatchShell>
			</Suspense>
		</div>
	);
}
