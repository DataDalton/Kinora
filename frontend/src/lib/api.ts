import axios, { type InternalAxiosRequestConfig } from "axios";
import { matchesPath, openPaths, signInPaths } from "@/lib/openPaths";

const API_URL =
	process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

// No default Content-Type. axios sends plain objects as JSON and lets the browser set the
// multipart boundary for FormData bodies such as backup restores.
export const api = axios.create({
	baseURL: API_URL,
});

const ACCESS_TOKEN_MAX_AGE = 60 * 60 * 24 * 7;
const REFRESH_TOKEN_MAX_AGE = 60 * 60 * 24 * 30;

function readCookie(name: string): string | null {
	const row = document.cookie
		.split("; ")
		.find((entry) => entry.startsWith(`${name}=`));
	return row ? row.slice(name.length + 1) || null : null;
}

// Keeps a signed-in token pair in the cookies every page and the proxy read.
export function storeTokens(accessToken: string, refreshToken: string): void {
	document.cookie = `access_token=${accessToken}; path=/; max-age=${ACCESS_TOKEN_MAX_AGE}; SameSite=Lax`;
	document.cookie = `refresh_token=${refreshToken}; path=/; max-age=${REFRESH_TOKEN_MAX_AGE}; SameSite=Lax`;
}

function clearTokens(): void {
	document.cookie = "access_token=; path=/; max-age=0";
	document.cookie = "refresh_token=; path=/; max-age=0";
}

api.interceptors.request.use((config) => {
	const token = readCookie("access_token");
	if (token) {
		config.headers.Authorization = `Bearer ${token}`;
	}
	return config;
});

// The server's explanation from a FastAPI error body. detail is a string for raised
// HTTP errors and a list of field errors for request validation failures.
function serverDetail(data: unknown): string | null {
	const detail = (data as { detail?: unknown } | undefined)?.detail;
	if (typeof detail === "string") return detail;
	// Refusals that carry a machine-readable code send {code, message}.
	const message = (detail as { message?: unknown } | undefined)?.message;
	if (typeof message === "string") return message;
	if (Array.isArray(detail) && typeof detail[0]?.msg === "string") {
		return detail[0].msg;
	}
	return null;
}

// Sign-in requests answer 401 for wrong credentials, which a token refresh cannot fix.
const SIGN_IN_PATHS = [
	"/auth/login",
	"/auth/refresh",
	"/auth/verify-2fa",
	"/auth/forward-auth",
	"/auth/oidc/callback",
];

function isSignInRequest(config: InternalAxiosRequestConfig): boolean {
	const url = config.url ?? "";
	return SIGN_IN_PATHS.some((path) => url.includes(path));
}

// One refresh is shared by every request that failed while it was running.
let pendingRefresh: Promise<string | null> | null = null;

export function refreshAccessToken(): Promise<string | null> {
	if (pendingRefresh) return pendingRefresh;
	const refreshToken = readCookie("refresh_token");
	if (!refreshToken) return Promise.resolve(null);
	pendingRefresh = axios
		.post(`${API_URL}/auth/refresh`, { refresh_token: refreshToken })
		.then((response) => {
			storeTokens(
				response.data.access_token,
				response.data.refresh_token,
			);
			return response.data.access_token as string;
		})
		.catch(() => null)
		.finally(() => {
			pendingRefresh = null;
		});
	return pendingRefresh;
}

type RetriableConfig = InternalAxiosRequestConfig & {
	refreshRetried?: boolean;
};

api.interceptors.response.use(
	(response) => response,
	async (error) => {
		// A request for a file gets its error as a file too, so its JSON is read back first.
		if (error.response?.data instanceof Blob) {
			error.response.data = await error.response.data
				.text()
				.then(JSON.parse)
				.catch(() => undefined);
		}
		// Replaces the generic "Request failed with status code N" so any handler that
		// shows error.message shows the server's reason instead.
		const detail = serverDetail(error.response?.data);
		if (detail) error.message = detail;

		const config = error.config as RetriableConfig | undefined;
		if (
			error.response?.status === 401 &&
			config &&
			!isSignInRequest(config)
		) {
			// An expired access token is replaced once with the refresh token, and the
			// request runs again with the new one.
			if (!config.refreshRetried) {
				config.refreshRetried = true;
				const accessToken = await refreshAccessToken();
				if (accessToken) {
					config.headers.Authorization = `Bearer ${accessToken}`;
					return api(config);
				}
			}
			// Sign-in pages and open pages such as a party guest's page work without a
			// session, so a failed request there stays on the page.
			const pathname = window.location.pathname;
			if (
				!signInPaths.includes(pathname) &&
				!matchesPath(pathname, openPaths)
			) {
				clearTokens();
				window.location.href = "/login";
			}
		}
		return Promise.reject(error);
	},
);

export default api;
