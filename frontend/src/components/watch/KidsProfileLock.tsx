"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useActiveProfile } from "./useViewerProfiles";

// Routes a kids profile may open. Everything else belongs to Manage.
const KIDS_ALLOWED_PREFIXES = ["/watch", "/play", "/login", "/register"];

export function isKidsAllowedPath(pathname: string): boolean {
	return KIDS_ALLOWED_PREFIXES.some(
		(prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
	);
}

// Keeps a kids profile inside Watch mode. Rendered by the navigation, which already
// tracks the pathname, so manage routes send a kids profile back to /watch.
export default function KidsProfileLock({ pathname }: { pathname: string }) {
	const router = useRouter();
	const { data: profile } = useActiveProfile();
	const locked = profile?.isKids === true && !isKidsAllowedPath(pathname);

	useEffect(() => {
		if (locked) router.replace("/watch");
	}, [locked, router]);

	if (!locked) return null;
	// Covers the manage page until the redirect lands.
	return (
		<div
			className="fixed inset-0 z-[60] bg-background"
			aria-hidden="true"
			data-testid="kids-lock-cover"
		/>
	);
}
