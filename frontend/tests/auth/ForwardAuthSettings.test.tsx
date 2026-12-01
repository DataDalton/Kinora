import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import ForwardAuthSettings from "@/components/ForwardAuthSettings";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});

describe("ForwardAuthSettings", () => {
	test("saves the switch and the list, then reads both back", async () => {
		const stored: Record<string, string> = {
			forward_auth_enabled: "false",
			forward_auth_trusted_proxies: "[]",
		};
		vi.mocked(api.get).mockImplementation(async (url: string) => ({
			data: { value: stored[url.replace("/settings/", "")] },
		}));
		vi.mocked(api.put).mockImplementation(
			async (url: string, body: unknown) => {
				stored[url.replace("/settings/", "")] = (
					body as { value: string }
				).value;
				return { data: {} };
			},
		);

		renderWithClient(<ForwardAuthSettings />);
		const toggle = await screen.findByRole("switch");
		expect(toggle.getAttribute("aria-checked")).toBe("false");

		fireEvent.click(toggle);
		fireEvent.change(screen.getByPlaceholderText(/172\.18\.0\.1/), {
			target: { value: "172.18.0.2" },
		});
		fireEvent.click(screen.getByText("Add"));
		const readsBefore = vi.mocked(api.get).mock.calls.length;
		fireEvent.click(screen.getByText("Save Settings"));

		await waitFor(() =>
			expect(
				screen.getByText("Settings saved successfully!"),
			).toBeTruthy(),
		);
		expect(stored.forward_auth_enabled).toBe("true");
		expect(JSON.parse(stored.forward_auth_trusted_proxies)).toEqual([
			"172.18.0.2",
		]);
		expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThan(
			readsBefore,
		);
		expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe(
			"true",
		);
	});

	test("a rejected save shows the validation messages as text", async () => {
		vi.mocked(api.get).mockResolvedValue({ data: { value: "[]" } });
		vi.mocked(api.put).mockRejectedValue({
			response: {
				status: 422,
				data: {
					detail: [
						{
							type: "value_error",
							loc: ["body", "value"],
							msg: "Value error, not a valid address",
						},
					],
				},
			},
		});

		renderWithClient(<ForwardAuthSettings />);
		await screen.findByRole("switch");
		fireEvent.click(screen.getByText("Save Settings"));

		expect(
			await screen.findByText("Value error, not a valid address"),
		).toBeTruthy();
	});
});
