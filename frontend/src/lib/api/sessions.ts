import api from "../api";

// A device signed in to the account, as the backend lists it.
export interface UserSession {
	id: string;
	deviceName: string;
	browser: string;
	os: string;
	ipAddress: string | null;
	kind: string;
	createdAt: string;
	lastSeenAt: string;
	// True for the device the request was made from.
	current: boolean;
}

export const SESSIONS_QUERY_KEY = ["user-sessions"];

export async function listSessions(): Promise<UserSession[]> {
	const response = await api.get("/auth/sessions");
	return response.data;
}

// Signs out one device. Its tokens stop working at once.
export async function revokeSession(sessionId: string): Promise<void> {
	await api.delete(`/auth/sessions/${encodeURIComponent(sessionId)}`);
}

// Signs out every device except this one and returns how many were signed out.
export async function revokeOtherSessions(): Promise<number> {
	const response = await api.post("/auth/sessions/revoke-others");
	return response.data.revoked;
}

// Ends this device's session on the server. The refresh token lets the server find the
// session when the access token has already expired.
export async function logoutSession(
	refreshToken: string | null,
): Promise<void> {
	await api.post(
		"/auth/logout",
		refreshToken ? { refresh_token: refreshToken } : {},
	);
}
