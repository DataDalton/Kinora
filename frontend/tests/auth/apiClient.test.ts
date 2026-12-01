import axios, {
	AxiosHeaders,
	type AxiosAdapter,
	type InternalAxiosRequestConfig,
} from "axios";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";

function respond(
	config: InternalAxiosRequestConfig,
	status: number,
	data: unknown,
) {
	const response = { data, status, statusText: "", headers: {}, config };
	if (status >= 400) {
		const error = new axios.AxiosError(
			"failed",
			undefined,
			config,
			null,
			response,
		);
		return Promise.reject(error);
	}
	return Promise.resolve(response);
}

describe("api client", () => {
	const originalAdapter = api.defaults.adapter;

	beforeEach(() => {
		document.cookie = "access_token=expired; path=/";
		document.cookie = "refresh_token=refresh-1; path=/";
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
		document.cookie = "access_token=; path=/; max-age=0";
		document.cookie = "refresh_token=; path=/; max-age=0";
	});

	test("FormData bodies are sent as they are, never as JSON", async () => {
		const seen: InternalAxiosRequestConfig[] = [];
		api.defaults.adapter = ((config: InternalAxiosRequestConfig) => {
			seen.push(config);
			return respond(config, 200, {});
		}) as AxiosAdapter;
		const form = new FormData();
		form.append("file", new Blob(["backup"]), "backup.sql");
		await api.post("/admin/restore", form);
		expect(seen[0].data).toBe(form);
		const contentType = AxiosHeaders.from(seen[0].headers).getContentType();
		expect(String(contentType ?? "")).not.toContain("application/json");
	});

	test("a 401 is retried once with a refreshed token", async () => {
		const authorizations: string[] = [];
		api.defaults.adapter = ((config: InternalAxiosRequestConfig) => {
			const authorization = String(config.headers.Authorization);
			authorizations.push(authorization);
			return authorization === "Bearer fresh-access"
				? respond(config, 200, { ok: true })
				: respond(config, 401, { detail: "expired" });
		}) as AxiosAdapter;
		const refresh = vi.spyOn(axios, "post").mockResolvedValue({
			data: { access_token: "fresh-access", refresh_token: "refresh-2" },
		});

		const response = await api.get("/auth/me");

		expect(response.data).toEqual({ ok: true });
		expect(refresh).toHaveBeenCalledTimes(1);
		expect(refresh.mock.calls[0][1]).toEqual({
			refresh_token: "refresh-1",
		});
		expect(authorizations).toEqual([
			"Bearer expired",
			"Bearer fresh-access",
		]);
		expect(document.cookie).toContain("refresh_token=refresh-2");
	});

	test("a failed sign-in is never answered with a refresh", async () => {
		api.defaults.adapter = ((config: InternalAxiosRequestConfig) =>
			respond(config, 401, {
				detail: "Incorrect username or password",
			})) as AxiosAdapter;
		const refresh = vi.spyOn(axios, "post");
		await expect(api.post("/auth/login", {})).rejects.toThrow(
			"Incorrect username or password",
		);
		expect(refresh).not.toHaveBeenCalled();
	});
});
