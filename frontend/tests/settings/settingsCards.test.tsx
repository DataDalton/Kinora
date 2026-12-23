import { screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import UpdateNotice from "@/components/settings/UpdateNotice";
import UserInvitesCard from "@/components/settings/UserInvitesCard";
import type { PermissionGroup } from "@/types/permission";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

const get = vi.mocked(api.get);

const GROUPS = [
	{ id: 2, name: "requester", displayName: "Requester", color: "#123456" },
] as PermissionGroup[];

function invites(dialogOpen: boolean) {
	return (
		<UserInvitesCard
			groups={GROUPS}
			dialogOpen={dialogOpen}
			onDialogClose={() => {}}
		/>
	);
}

beforeEach(() => vi.clearAllMocks());

test.each([
	[{ latest: "0.4.0", updateAvailable: false, checked: true }, "Up to date"],
	[
		{ latest: "0.5.0", updateAvailable: true, checked: true },
		"0.5.0 is available",
	],
	[{ latest: null, checked: false }, "Couldn't check for updates"],
])(
	"the version card says how the running version compares",
	async (status, text) => {
		get.mockResolvedValue({ data: { version: "0.4.1", ...status } });
		renderWithClient(<UpdateNotice />);
		expect(
			await screen.findByRole("heading", { name: "Kinora 0.4.1" }),
		).toBeTruthy();
		expect(screen.getByText(text)).toBeTruthy();
		expect(
			Boolean(screen.queryByLabelText("Copy the update command")),
		).toBe(text === "0.5.0 is available");
	},
);

test("an account that may not see releases gets only the version", async () => {
	get.mockResolvedValue({ data: { version: "0.4.1" } });
	renderWithClient(<UpdateNotice />);
	await screen.findByRole("heading", { name: "Kinora 0.4.1" });
	expect(screen.queryByText("Up to date")).toBeNull();
});

test("pending invites show only while there are some", async () => {
	get.mockResolvedValue({
		data: { invites: [], hoursChoices: [24], defaultHours: 24 },
	});
	const { unmount } = renderWithClient(invites(true));
	await screen.findByRole("heading", { name: "Invite User" });
	expect(screen.queryByText("Pending Invites")).toBeNull();
	unmount();

	get.mockResolvedValue({
		data: {
			invites: [
				{
					id: 5,
					note: "Sam",
					group_names: ["requester"],
					created_at: "2026-12-23T10:00:00Z",
					expires_at: "2026-12-30T10:00:00Z",
					created_by: "admin",
				},
			],
			hoursChoices: [24],
			defaultHours: 24,
		},
	});
	renderWithClient(invites(false));
	expect(await screen.findByText("Pending Invites")).toBeTruthy();
	expect(screen.getByText("Sam")).toBeTruthy();
	expect(screen.getByText("Requester")).toBeTruthy();
	expect(screen.getByRole("button", { name: "Withdraw" })).toBeTruthy();
});
