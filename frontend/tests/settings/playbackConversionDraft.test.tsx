import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, test } from "vitest";
import PlaybackConversionSettings from "@/components/PlaybackConversionSettings";
import { api } from "@/lib/api";
import { renderWithClient } from "../renderWithClient";

describe("conversions while playing draft", () => {
	const originalAdapter = api.defaults.adapter;
	let storedValue = "2";

	beforeEach(() => {
		storedValue = "2";
		api.defaults.adapter = (async (config: InternalAxiosRequestConfig) => ({
			data: config.method === "get" ? { value: storedValue } : {},
			status: 200,
			statusText: "",
			headers: {},
			config,
		})) as AxiosAdapter;
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
	});

	async function input() {
		return (await screen.findByLabelText(
			"Conversions while playing",
		)) as HTMLInputElement;
	}

	test("an edit stays while the stored value is unchanged", async () => {
		const { queryClient } = renderWithClient(
			<PlaybackConversionSettings />,
		);
		const field = await input();
		await waitFor(() => expect(field.value).toBe("2"));
		fireEvent.change(field, { target: { value: "7" } });

		await act(() =>
			queryClient.refetchQueries({
				queryKey: ["settings", "playback_max_conversions"],
			}),
		);
		expect(field.value).toBe("7");
	});

	test("the draft restarts from a new stored value", async () => {
		const { queryClient } = renderWithClient(
			<PlaybackConversionSettings />,
		);
		const field = await input();
		await waitFor(() => expect(field.value).toBe("2"));
		fireEvent.change(field, { target: { value: "7" } });

		storedValue = "5";
		await act(() =>
			queryClient.refetchQueries({
				queryKey: ["settings", "playback_max_conversions"],
			}),
		);
		await waitFor(() => expect(field.value).toBe("5"));
	});
});
