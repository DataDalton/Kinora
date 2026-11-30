import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshStateNotice from "@/components/settings/mesh/MeshStateNotice";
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

describe("MeshStateNotice", () => {
	test("shows nothing while the mesh runs", () => {
		const { container } = renderWithClient(
			<MeshStateNotice
				overview={makeOverview({ enabled: true })}
				onOpenTab={vi.fn()}
			/>,
		);
		expect(container.textContent).toBe("");
	});

	test("a paused mesh says so and Resume sends paused false", async () => {
		renderWithClient(
			<MeshStateNotice
				overview={makeOverview({ enabled: false, paused: true })}
				onOpenTab={vi.fn()}
			/>,
		);
		expect(document.body.textContent).toContain("The mesh is paused.");
		fireEvent.click(screen.getByRole("button", { name: "Resume" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/mesh/pause", { paused: false }),
		);
		await waitFor(() =>
			expect(toast.success).toHaveBeenCalledWith("Mesh resumed"),
		);
	});

	test("a failed resume shows an error", async () => {
		put.mockRejectedValue({ response: { data: { detail: "Busy" } } });
		renderWithClient(
			<MeshStateNotice
				overview={makeOverview({ enabled: false, paused: true })}
				onOpenTab={vi.fn()}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Resume" }));
		await waitFor(() =>
			expect(toast.error).toHaveBeenCalledWith(
				"Couldn't change the mesh",
				{
					description: "Busy",
				},
			),
		);
	});

	test("a mesh with nothing to run on links to the Private and Global tabs", () => {
		const onOpenTab = vi.fn();
		renderWithClient(
			<MeshStateNotice
				overview={makeOverview({
					enabled: false,
					paused: false,
					run_wanted: false,
				})}
				onOpenTab={onOpenTab}
			/>,
		);
		expect(document.body.textContent).toContain(
			"Until then nothing is shared or used.",
		);
		expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "Private meshes" }));
		expect(onOpenTab).toHaveBeenLastCalledWith("meshes");
		fireEvent.click(screen.getByRole("button", { name: "Global" }));
		expect(onOpenTab).toHaveBeenLastCalledWith("global");
		expect(put).not.toHaveBeenCalled();
	});
});
