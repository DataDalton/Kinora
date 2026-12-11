import { ReactNode } from "react";

// Guest pages cover the app chrome with a black stage, since a guest sees only the party.
export default function PartyGuestLayout({
	children,
}: {
	children: ReactNode;
}) {
	return (
		<div
			className="fixed inset-0 z-[60] overflow-hidden"
			style={{ backgroundColor: "#000" }}
		>
			{children}
		</div>
	);
}
