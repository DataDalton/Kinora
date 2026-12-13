// Pages reachable with or without a session. The OIDC provider returns a signed-out user to
// its callback to finish sign-in, and a signed-in user there to finish linking an account.
// /tv redirects the Downloader app on a TV, which has no session, to the TV app download.
// /party/{invite} is the guest page of a watch party, opened without an account.
// /clip/{token} plays a clip shared by an expiring link, also without an account.
export const openPaths = ["/auth/oidc/callback", "/tv", "/party", "/clip"];

// Sign-in pages. A signed-out visitor may open them and a signed-in one is sent home.
// The register page also runs the first-admin setup on a fresh install and takes invite
// links. /reset-password sets a new password through a link an admin made.
export const signInPaths = ["/login", "/register", "/reset-password"];

// Whether the path is one of the given pages or a page below one of them.
export function matchesPath(pathname: string, paths: string[]): boolean {
	return paths.some(
		(path) => pathname === path || pathname.startsWith(`${path}/`),
	);
}
