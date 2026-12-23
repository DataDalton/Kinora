import { screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import RegistrationSettings from "@/components/RegistrationSettings";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});

describe("RegistrationSettings", () => {
	test("shows the boolean the backend resolves", async () => {
		vi.mocked(api.get).mockResolvedValue({ data: { enabled: false } });
		renderWithClient(<RegistrationSettings />);
		await waitFor(() =>
			expect(
				screen.getByText("Only people you invite can join"),
			).toBeTruthy(),
		);
		expect(api.get).toHaveBeenCalledWith("/auth/registration-status");
		const toggle = screen.getByRole("checkbox") as HTMLInputElement;
		expect(toggle.checked).toBe(false);
	});
});
