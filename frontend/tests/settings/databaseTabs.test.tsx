import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import DatabaseBackupSection from "@/components/settings/DatabaseBackupSection";
import { renderWithClient } from "../renderWithClient";

const address = vi.hoisted(() => ({ query: "", push: vi.fn() }));
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: address.push }),
	useSearchParams: () => new URLSearchParams(address.query),
}));
vi.mock("@/lib/api", () => ({ api: { get: vi.fn() } }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
vi.mock("@/components/settings/BackupsCard", () => ({
	default: () => <p>The backups</p>,
}));

beforeEach(() => {
	address.push.mockClear();
	vi.mocked(api.get).mockResolvedValue({ data: {} });
});

test("the overview is the first tab and the one that opens", () => {
	address.query = "section=database";
	renderWithClient(<DatabaseBackupSection />);
	const labels = screen.getAllByRole("button").map((b) => b.textContent);
	expect(labels.slice(0, 3)).toEqual(["Overview", "Backups", "Tables"]);
	expect(screen.getByText("Database size")).toBeTruthy();
	expect(screen.queryByText("The backups")).toBeNull();

	fireEvent.click(screen.getByRole("button", { name: "Backups" }));
	expect(address.push).toHaveBeenCalledWith(
		"/settings?section=database&tab=backup",
		{ scroll: false },
	);
});

test("a link can open the backups directly", () => {
	address.query = "section=database&tab=backup";
	renderWithClient(<DatabaseBackupSection />);
	expect(screen.getByText("The backups")).toBeTruthy();
});
