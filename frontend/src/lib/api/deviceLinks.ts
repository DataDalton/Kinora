import api from "../api";

// Characters of a user code, matching USER_CODE_ALPHABET of the backend. Vowels and
// characters that read alike are left out.
export const USER_CODE_ALPHABET = "CDFGHJKMNPQRTVWXY2346789";
export const USER_CODE_LENGTH = 8;

// A sign-in link started by this device, as POST /auth/device/start returns it.
export interface DeviceLinkStart {
	// Kept by this device only. It polls with it.
	deviceCode: string;
	userCode: string;
	deviceName: string;
	verificationUrl: string;
	verificationUrlComplete: string;
	// PNG data URL of the QR code for verificationUrlComplete, or null when it could not be drawn.
	qrCode: string | null;
	expiresIn: number;
	// Seconds between two polls.
	interval: number;
}

// certificate_mismatch only answers a TV that reported the root certificate of its local
// network connection, which a browser never does.
export type DeviceLinkPollStatus =
	| "pending"
	| "slow_down"
	| "denied"
	| "expired"
	| "certificate_mismatch"
	| "approved";

export interface DeviceLinkPoll {
	status: DeviceLinkPollStatus;
	interval: number;
	// The rest is set when the status is approved.
	accessToken: string | null;
	refreshToken: string | null;
	serverId: string | null;
	localAddresses: string[] | null;
	publicAddress: string | null;
	rootCertificate: string | null;
	rootCertificateSha256: string | null;
}

// A device asking to sign in, as the approving phone sees it.
export interface DeviceLinkInfo {
	userCode: string;
	deviceName: string;
	browser: string;
	os: string;
	ipAddress: string | null;
	createdAt: string;
	expiresAt: string;
	// Why this sign-in may not approve, such as a kids profile, or null.
	approvalBlockedReason: string | null;
}

export interface DeviceLinkDecision {
	status: "approved" | "denied";
	deviceName: string;
	profileId: number | null;
}

// The user code as stored, from typed text with any case, spaces or dashes. Characters
// outside the alphabet are dropped and the result is cut to the code length.
export function normalizeUserCode(value: string): string {
	return value
		.toUpperCase()
		.split("")
		.filter((character) => USER_CODE_ALPHABET.includes(character))
		.join("")
		.slice(0, USER_CODE_LENGTH);
}

// The user code in two halves with a dash, as the TV shows it.
export function formatUserCode(code: string): string {
	const half = USER_CODE_LENGTH / 2;
	return code.length > half
		? `${code.slice(0, half)}-${code.slice(half)}`
		: code;
}

export async function startDeviceLink(): Promise<DeviceLinkStart> {
	const response = await api.post("/auth/device/start");
	return response.data;
}

export async function pollDeviceLink(
	deviceCode: string,
): Promise<DeviceLinkPoll> {
	const response = await api.post("/auth/device/poll", { deviceCode });
	return response.data;
}

export async function getDeviceLink(userCode: string): Promise<DeviceLinkInfo> {
	const response = await api.get(
		`/auth/device/${encodeURIComponent(userCode)}`,
	);
	return response.data;
}

export async function approveDeviceLink(
	userCode: string,
	profileId: number | null,
	pin?: string,
): Promise<DeviceLinkDecision> {
	const response = await api.post(
		`/auth/device/${encodeURIComponent(userCode)}/approve`,
		{ profileId, pin },
	);
	return response.data;
}

export async function denyDeviceLink(
	userCode: string,
): Promise<DeviceLinkDecision> {
	const response = await api.post(
		`/auth/device/${encodeURIComponent(userCode)}/deny`,
	);
	return response.data;
}
