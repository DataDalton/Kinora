import { useQuery } from "@tanstack/react-query";
import { api } from "../api";

export const TV_APP_QUERY_KEY = ["apps", "android"];
export const TV_APP_REPOSITORY_SETTING = "android_app_repository";

// Newest Android TV app release on GitHub. available is false before the first release
// and while the newest release carries no APK.
export interface AndroidRelease {
	repository: string;
	releasesUrl: string;
	available: boolean;
	version: string | null;
	tagName: string | null;
	name: string | null;
	publishedAt: string | null;
	releaseUrl: string | null;
	fileName: string | null;
	downloadUrl: string | null;
	size: number | null;
	sha256: string | null;
	notes: string | null;
	// PNG data URL of a QR code for downloadUrl.
	qrCode: string | null;
	// Path on this web app that redirects to downloadUrl.
	shortPath: string;
	checkedAt: string;
}

export async function getAndroidRelease(): Promise<AndroidRelease> {
	const response = await api.get<AndroidRelease>("/apps/android");
	return response.data;
}

export function useAndroidRelease() {
	return useQuery({
		queryKey: TV_APP_QUERY_KEY,
		queryFn: getAndroidRelease,
		retry: false,
		staleTime: 5 * 60 * 1000,
	});
}

// The address typed into Downloader on the TV, on the origin this page was opened from.
export function shortDownloadLink(origin: string, shortPath: string): string {
	return `${origin.replace(/\/+$/, "")}${shortPath}`;
}
