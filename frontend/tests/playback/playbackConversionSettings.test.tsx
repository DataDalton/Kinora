import { fireEvent, screen, waitFor } from "@testing-library/react";
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
import PlaybackConversionSettings from "@/components/PlaybackConversionSettings";
import { api } from "@/lib/api";
import { renderWithClient } from "../renderWithClient";

describe("conversions while playing setting", () => {
	const originalAdapter = api.defaults.adapter;
	let sent: InternalAxiosRequestConfig[] = [];
	let readStatus = 200;

	beforeEach(() => {
		sent = [];
		readStatus = 200;
		api.defaults.adapter = (async (config: InternalAxiosRequestConfig) => {
			sent.push(config);
			if (config.method === "get" && readStatus !== 200) {
				return Promise.reject({
					response: { status: readStatus, data: {} },
					config,
				});
			}
			return {
				data: config.method === "get" ? { value: "2" } : {},
				status: 200,
				statusText: "",
				headers: {},
				config,
			};
		}) as AxiosAdapter;
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
	});

	test("shows the stored limit and saves a new one", async () => {
		renderWithClient(<PlaybackConversionSettings />);
		const input = (await screen.findByLabelText(
			"Conversions while playing",
		)) as HTMLInputElement;
		await waitFor(() => expect(input.value).toBe("2"));

		fireEvent.change(input, { target: { value: "4" } });
		fireEvent.click(screen.getByText("Save"));
		await waitFor(() =>
			expect(sent.some((config) => config.method === "put")).toBe(true),
		);
		const put = sent.find((config) => config.method === "put")!;
		expect(put.url).toBe("/settings/playback_max_conversions");
		expect(JSON.parse(put.data)).toEqual({ value: "4" });
	});

	test("refuses a value that is not a whole number", async () => {
		renderWithClient(<PlaybackConversionSettings />);
		const input = (await screen.findByLabelText(
			"Conversions while playing",
		)) as HTMLInputElement;
		await waitFor(() => expect(input.value).toBe("2"));
		fireEvent.change(input, { target: { value: "1.5" } });
		expect(
			screen.getByText("Enter a whole number from 0 to 32."),
		).toBeTruthy();
		expect(
			(screen.getByText("Save").closest("button") as HTMLButtonElement)
				.disabled,
		).toBe(true);
	});

	test("renders nothing for a user who cannot read app settings", async () => {
		readStatus = 403;
		const { container } = renderWithClient(<PlaybackConversionSettings />);
		await waitFor(() => expect(container.innerHTML).toBe(""));
	});
});

describe("automatic conversion limit", () => {
	const originalAdapter = api.defaults.adapter;
	let sent: InternalAxiosRequestConfig[] = [];

	beforeEach(() => {
		sent = [];
		api.defaults.adapter = (async (config: InternalAxiosRequestConfig) => {
			sent.push(config);
			const data =
				config.url === "/transcoding/benchmarks"
					? {
							active: [],
							history: [],
							limit: {
								setting: "auto",
								automatic: true,
								streams: 2,
								weights: { video: 1, hdr: 1 },
								benchmarkRunId: null,
								measuredAt: null,
							},
						}
					: config.method === "get"
						? { value: "auto" }
						: {};
			return { data, status: 200, statusText: "", headers: {}, config };
		}) as AxiosAdapter;
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
	});

	test("explains the limit before any benchmark and switches to a fixed number", async () => {
		renderWithClient(<PlaybackConversionSettings />);
		expect(
			await screen.findByText(
				/No benchmark has run yet, so the limit is 2/,
			),
		).toBeTruthy();
		fireEvent.click(
			screen.getByRole("button", { name: "Conversion limit mode" }),
		);
		fireEvent.click(await screen.findByText("Fixed number"));
		const input = (await screen.findByLabelText(
			"Conversions while playing",
		)) as HTMLInputElement;
		fireEvent.change(input, { target: { value: "5" } });
		fireEvent.click(screen.getByText("Save"));
		await waitFor(() =>
			expect(sent.some((config) => config.method === "put")).toBe(true),
		);
		const put = sent.find((config) => config.method === "put")!;
		expect(JSON.parse(put.data)).toEqual({ value: "5" });
	});
});
