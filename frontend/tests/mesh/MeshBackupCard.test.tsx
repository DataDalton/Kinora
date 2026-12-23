import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshBackupCard from "@/components/settings/mesh/MeshBackupCard";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const state = {
	settings: {
		backup_store: true,
		backup_hold: false,
		backup_hold_cap_kb: 2048,
		backup_include_key: false,
	},
	own: null,
	fetch: null,
	held: [],
	held_bytes: 0,
	limits: {
		max_blob: 262144,
		min_password: 12,
		keep_days: 90,
		hold_cap_kb_min: 256,
		hold_cap_kb_max: 65536,
	},
	included: ["app settings"],
	left_out: ["Passwords"],
};

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(api.get).mockResolvedValue({ data: state });
	URL.createObjectURL = vi.fn(() => "blob:copy");
});

test("making a copy sends it to friends and saves no file here", async () => {
	vi.mocked(api.post).mockResolvedValue({
		data: { serial: 1, size: 10, rows: 4, includes_key: false },
	});
	renderWithClient(<MeshBackupCard meshEnabled />);
	const password = await screen.findByPlaceholderText(/at least 12/);
	fireEvent.change(password, { target: { value: "a long password" } });
	fireEvent.change(screen.getByPlaceholderText("Repeat the password"), {
		target: { value: "a long password" },
	});
	fireEvent.click(screen.getByRole("button", { name: "Make copy" }));
	await waitFor(() => expect(toast.success).toHaveBeenCalled());
	expect(api.post).toHaveBeenCalledWith("/mesh/backup", {
		password: "a long password",
	});
	expect(URL.createObjectURL).not.toHaveBeenCalled();
});

test("a restore starts from the copy friends keep, or a file one saved", async () => {
	renderWithClient(<MeshBackupCard meshEnabled />);
	const source = await screen.findByRole("button", { name: "Restore from" });
	expect(source.textContent).toContain("The copy friends keep");
	fireEvent.click(source);
	expect(
		screen.getAllByRole("option").map((option) => option.textContent),
	).toEqual(["The copy friends keep", "A file a friend saved"]);
});
