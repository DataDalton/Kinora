import api from "../api";

export interface QualityChoice<T extends string = string> {
	value: T;
	label: string;
	description?: string | null;
}

// The choices of the profile picture settings on this server.
export interface QualityOptions {
	hdrModes: QualityChoice[];
	// "auto" first, then the curves the stream service's tone mapper offers.
	toneMappings: QualityChoice[];
	toneMapFilter: string | null;
	// How Dolby Vision profile 5 is converted, or null when it can't be.
	dolbyVision: string | null;
	qualityLevels: QualityChoice[];
}

// An HDR file the active profile can play, for picking a preview frame.
export interface HdrFile {
	fileId: number;
	title: string;
	fileName: string | null;
	hdrType: string;
	dolbyVisionProfile: number | null;
	duration: number | null;
}

export const QUALITY_OPTIONS_QUERY_KEY = ["playback", "quality-options"];
export const HDR_FILES_QUERY_KEY = ["playback", "hdr-files"];
export const REMOTE_BANDWIDTH_SETTING = "playback_remote_bandwidth_mbps";

export async function fetchQualityOptions(): Promise<QualityOptions> {
	const response = await api.get("/playback/quality-options");
	return response.data;
}

export async function fetchHdrFiles(): Promise<HdrFile[]> {
	const response = await api.get("/playback/hdr-files");
	return response.data;
}

// One frame as a PNG, a plain conversion on the left and the tone mapped picture on the right.
export async function fetchHdrPreview(
	fileId: number,
	position: number,
	toneMapping: string,
): Promise<Blob> {
	const response = await api.get("/playback/hdr-preview", {
		params: { fileId, position, toneMapping },
		responseType: "blob",
	});
	return response.data;
}
