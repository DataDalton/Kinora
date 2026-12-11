import { ReactNode } from "react";

// Clip links cover the app chrome with a black stage, since whoever opens one sees only the clip.
export default function ClipLinkLayout({ children }: { children: ReactNode }) {
	return (
		<div
			className="fixed inset-0 z-[60] overflow-hidden"
			style={{ backgroundColor: "#000" }}
		>
			{children}
		</div>
	);
}
