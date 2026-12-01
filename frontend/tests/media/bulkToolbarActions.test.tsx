import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import api from "@/lib/api";
import BulkSelectionToolbar from "@/components/BulkSelectionToolbar";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));

const get = vi.mocked(api.get);

beforeEach(() => {
	get.mockReset();
	get.mockResolvedValue({ data: [] });
});

function renderToolbar(hiddenActions?: any[]) {
	renderWithClient(
		<BulkSelectionToolbar
			mediaType="track"
			selectedIds={[1]}
			totalCount={2}
			onSelectAll={() => {}}
			onDeselectAll={() => {}}
			onSelectionModeToggle={() => {}}
			isSelectionMode
			hiddenActions={hiddenActions}
		/>,
	);
	fireEvent.click(screen.getByRole("button", { name: /Actions/ }));
}

test("every action shows when none are hidden", () => {
	renderToolbar();
	for (const label of [
		"Rename Files",
		"Add Tags",
		"Remove Tags",
		"Change Media Profile",
		"Monitor Selected",
	]) {
		expect(screen.getByText(label)).toBeTruthy();
	}
});

test("hidden actions are left out of the menu", () => {
	renderToolbar(["rename", "add-tags", "remove-tags", "change-profile"]);
	for (const label of [
		"Rename Files",
		"Add Tags",
		"Remove Tags",
		"Change Media Profile",
	]) {
		expect(screen.queryByText(label)).toBeNull();
	}
	for (const label of [
		"Monitor Selected",
		"Rescan Files",
		"Refresh Metadata",
		"Remove from Library",
		"Delete from Disk",
	]) {
		expect(screen.getByText(label)).toBeTruthy();
	}
});
