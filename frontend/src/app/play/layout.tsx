import { ReactNode } from "react";
import { ShellCover } from "@/lib/shellCover";

// Covers the app chrome and the mobile navigation with a black stage for the player.
// Toasts sit above it so notifications still show during playback.
export default function PlayLayout({ children }: { children: ReactNode }) {
	return (
		<div
			className="fixed inset-0 z-[60] overflow-hidden"
			style={{ backgroundColor: "#000" }}
		>
			<ShellCover />
			{children}
		</div>
	);
}
