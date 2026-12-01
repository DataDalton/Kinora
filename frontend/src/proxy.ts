import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Sign-in pages. A signed-out visitor may open them and a signed-in one is sent home.
// The register page also runs the first-admin setup on a fresh install.
const signInPaths = ["/login", "/register"];

// Reachable with or without a session. The OIDC provider returns a signed-out user here
// to finish sign-in, and a signed-in user here to finish linking an account.
const openPaths = ["/auth/oidc/callback"];

function matchesPath(pathname: string, paths: string[]): boolean {
	return paths.some(
		(path) => pathname === path || pathname.startsWith(`${path}/`),
	);
}

export function proxy(request: NextRequest) {
	const token = request.cookies.get("access_token")?.value;
	const pathname = request.nextUrl.pathname;

	if (matchesPath(pathname, openPaths)) {
		return NextResponse.next();
	}

	const isSignInPath = matchesPath(pathname, signInPaths);

	if (!token && !isSignInPath) {
		return NextResponse.redirect(new URL("/login", request.url));
	}

	if (token && isSignInPath) {
		return NextResponse.redirect(new URL("/", request.url));
	}

	return NextResponse.next();
}

export const config = {
	matcher: [
		// The manifest, service worker, and icons are fetched without the session cookie,
		// so they must not redirect to the login page.
		"/((?!api|_next/static|_next/image|favicon.ico|manifest.webmanifest|sw.js|icons/).*)",
	],
};
