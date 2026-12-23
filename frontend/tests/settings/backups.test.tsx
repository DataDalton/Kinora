import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import BackupsCard from "@/components/settings/BackupsCard";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const remove = vi.mocked(api.delete);

const overview = {
	enabled: true,
	keep: 7,
	keep_choices: [3, 7, 14],
	folder: "/data/backups",
	backups: [
		{
			name: "kinora-backup-1.zip",
			size: 2048,
			created_at: "2026-12-21T03:00:00Z",
		},
	],
};

const refusal = (detail: string) => ({ response: { data: { detail } } });

async function openCard() {
	renderWithClient(<BackupsCard />);
	await screen.findByText("Saved backups (1)");
}

beforeEach(() => {
	vi.clearAllMocks();
	get.mockResolvedValue({ data: overview });
	URL.createObjectURL = vi.fn(() => "blob:backup");
	URL.revokeObjectURL = vi.fn();
});

describe("downloading", () => {
	const openNew = async () => {
		await openCard();
		fireEvent.click(
			screen.getByRole("button", { name: "Download backup" }),
		);
		return within(screen.getByRole("dialog"));
	};

	test("a short or mistyped password is caught before anything is asked for", async () => {
		await openNew();
		const dialog = screen.getByRole("dialog");
		const submit = within(dialog).getByRole("button", { name: "Download" });
		fireEvent.change(within(dialog).getByLabelText("Password"), {
			target: { value: "short" },
		});
		fireEvent.click(submit);
		expect(screen.getByRole("alert").textContent).toContain("at least 8");
		fireEvent.change(within(dialog).getByLabelText("Password"), {
			target: { value: "long enough" },
		});
		fireEvent.click(submit);
		expect(screen.getByRole("alert").textContent).toContain("differ");
		expect(post).not.toHaveBeenCalled();
	});

	test("the password goes with the request and the dialog closes after saving", async () => {
		post.mockResolvedValue({
			data: new Blob(["x"]),
			headers: {
				"content-disposition": 'attachment; filename="a.kinora"',
			},
		});
		const dialog = await openNew();
		fireEvent.change(dialog.getByLabelText("Password"), {
			target: { value: "long enough" },
		});
		fireEvent.change(dialog.getByLabelText("Repeat the password"), {
			target: { value: "long enough" },
		});
		fireEvent.click(dialog.getByRole("button", { name: "Download" }));
		await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
		expect(post).toHaveBeenCalledWith(
			"/admin/backups/download",
			{ password: "long enough", name: null },
			{ responseType: "blob" },
		);
		expect(URL.createObjectURL).toHaveBeenCalled();
	});

	test("a saved backup is downloaded by its name", async () => {
		post.mockRejectedValue(refusal("That backup is gone"));
		await openCard();
		fireEvent.click(
			screen.getByRole("button", { name: /Download the backup from/ }),
		);
		const dialog = within(screen.getByRole("dialog"));
		fireEvent.change(dialog.getByLabelText("Password"), {
			target: { value: "long enough" },
		});
		fireEvent.change(dialog.getByLabelText("Repeat the password"), {
			target: { value: "long enough" },
		});
		fireEvent.click(dialog.getByRole("button", { name: "Download" }));
		expect((await screen.findByRole("alert")).textContent).toBe(
			"That backup is gone",
		);
		expect(post.mock.calls[0][1]).toEqual({
			password: "long enough",
			name: "kinora-backup-1.zip",
		});
	});
});

describe("restoring", () => {
	test("a file needs its password, and both are sent", async () => {
		post.mockRejectedValue(refusal("The password is wrong"));
		await openCard();
		fireEvent.click(screen.getByRole("button", { name: "Restore" }));
		const dialog = screen.getByRole("dialog");
		const start = within(dialog).getByRole("button", { name: "Restore" });
		expect(start).toHaveProperty("disabled", true);
		const file = new File(["x"], "mine.kinora");
		fireEvent.change(dialog.querySelector('input[type="file"]')!, {
			target: { files: [file] },
		});
		expect(start).toHaveProperty("disabled", true);
		fireEvent.change(
			within(dialog).getByLabelText("Password of the backup"),
			{ target: { value: "secret words" } },
		);
		fireEvent.click(start);
		expect((await screen.findByRole("alert")).textContent).toBe(
			"The password is wrong",
		);
		const form = post.mock.calls[0][1] as FormData;
		expect(form.get("password")).toBe("secret words");
		expect((form.get("file") as File).name).toBe("mine.kinora");
		expect(form.get("name")).toBeNull();
	});

	test("a saved backup needs no password and shows its progress", async () => {
		post.mockResolvedValue({ data: { id: "job" } });
		get.mockImplementation(async (url: string) => ({
			data: url.includes("/restore/")
				? { phase: "failed", error: "The backup could not be read" }
				: overview,
		}));
		await openCard();
		fireEvent.click(
			screen.getByRole("button", { name: /Restore the backup from/ }),
		);
		const dialog = within(screen.getByRole("dialog"));
		fireEvent.click(dialog.getByRole("button", { name: "Restore" }));
		expect(await screen.findByText("Reading the backup")).toBeTruthy();
		const form = post.mock.calls[0][1] as FormData;
		expect(form.get("name")).toBe("kinora-backup-1.zip");
		expect(
			(await screen.findByRole("alert", {}, { timeout: 4000 }))
				.textContent,
		).toBe("The backup could not be read");
		expect(get).toHaveBeenCalledWith("/admin/backups/restore/job");
	});
});

test("a saved backup is removed only after confirming", async () => {
	remove.mockResolvedValue({ data: {} });
	await openCard();
	fireEvent.click(
		screen.getByRole("button", { name: /Remove the backup from/ }),
	);
	expect(remove).not.toHaveBeenCalled();
	fireEvent.click(screen.getByRole("button", { name: "Remove" }));
	await waitFor(() =>
		expect(remove).toHaveBeenCalledWith(
			"/admin/backups/kinora-backup-1.zip",
		),
	);
});
