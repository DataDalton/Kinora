import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { matchesPath, openPaths, signInPaths } from "@/lib/openPaths";

export function proxy(request: NextRequest) {
	const token = request.cookies.get("access_token")?.value;
	const pathname = request.nextUrl.pathname;

	if (matchesPath(pathname, openPaths)) {
		return NextResponse.next();
	}

	const isSignInPath = matchesPath(pathname, signInPaths);

	if (!token && !isSignInPath) {
		// The login page returns the visitor to the page they asked for.
		const loginUrl = new URL("/login", request.url);
		const requested = `${pathname}${request.nextUrl.search}`;
		if (requested !== "/") loginUrl.searchParams.set("next", requested);
		return NextResponse.redirect(loginUrl);
	}

	if (token && isSignInPath) {
		return NextResponse.redirect(new URL("/", request.url));
	}

	return NextResponse.next();
}

export const config = {
	matcher: [
		// The manifest, service worker, icons and audio worklets are fetched without the
		// session cookie, as by a guest in a watch party, so they must not redirect to the
		// login page.
		"/((?!api|_next/static|_next/image|favicon.ico|manifest.webmanifest|sw.js|sw-offline.js|icons/|worklets/).*)",
	],
};
