// The short address typed into the Downloader app on a TV. It needs no sign-in and sends
// the TV on to the API, which redirects to the APK of the newest TV app release.
const apiUrl =
	process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

export function GET(): Response {
	return new Response(null, {
		status: 302,
		headers: {
			Location: `${apiUrl}/apps/android/download`,
			"Cache-Control": "no-store",
		},
	});
}
