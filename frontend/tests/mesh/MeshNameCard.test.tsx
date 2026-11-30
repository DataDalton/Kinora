import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshNameCard from "@/components/settings/mesh/MeshNameCard";
import { renderWithClient } from "../renderWithClient";
import { makeOverview } from "./meshFixtures";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const put = vi.mocked(api.put);

beforeEach(() => {
	put.mockReset();
	put.mockResolvedValue({ data: {} });
	toast.success.mockReset();
	toast.error.mockReset();
});

function nameInput() {
	return screen.getByRole("textbox") as HTMLInputElement;
}

describe("MeshNameCard", () => {
	test("shows the saved name and keeps Save off until it is edited", () => {
		renderWithClient(<MeshNameCard overview={makeOverview()} />);
		expect(nameInput().value).toBe("Living room");
		expect(nameInput().maxLength).toBe(64);
		expect(
			(screen.getByRole("button", { name: "Save" }) as HTMLButtonElement)
				.disabled,
		).toBe(true);
	});

	test("saves the trimmed name with the configured port sent back unchanged", async () => {
		renderWithClient(<MeshNameCard overview={makeOverview()} />);
		fireEvent.change(nameInput(), { target: { value: "  Den  " } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
		expect(put).toHaveBeenCalledWith("/mesh/settings", {
			display_name: "Den",
			port: 5078,
		});
		await waitFor(() =>
			expect(toast.success).toHaveBeenCalledWith("Instance name saved"),
		);
	});

	test("an empty name is saved as null and a missing port as null", async () => {
		renderWithClient(
			<MeshNameCard
				overview={makeOverview({
					port: { configured: null } as never,
				})}
			/>,
		);
		fireEvent.change(nameInput(), { target: { value: "   " } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/mesh/settings", {
				display_name: null,
				port: null,
			}),
		);
	});

	test("a failed save shows the server's reason", async () => {
		put.mockRejectedValue({
			response: { data: { detail: "Name too long" } },
		});
		renderWithClient(<MeshNameCard overview={makeOverview()} />);
		fireEvent.change(nameInput(), { target: { value: "Den" } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
		expect(toast.error).toHaveBeenCalledWith(
			"Couldn't save the instance name",
			{ description: "Name too long" },
		);
	});
});
