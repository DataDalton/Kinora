import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ActivityPage from "@/app/activity/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		put: vi.fn(),
		post: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

// A torrent added by hand has no download history row, so the client list reports no
// download_status for it.
const HAND_ADDED = {
	hash: "a".repeat(40),
	name: "Hand-Added-Torrent",
	state: "downloading",
	group: "downloading",
	progress: 0.25,
	size: 1024 ** 3,
	category: "movies",
	added_on: 1764000000,
	download_status: null,
};
const TRACKED = {
	...HAND_ADDED,
	hash: "b".repeat(40),
	name: "Tracked-Torrent",
	download_status: "downloading",
};

function answer(torrents: unknown[]) {
	vi.mocked(api.get).mockImplementation(async (url: string) => {
		if (url === "/history/") return { data: [] };
		if (url === "/history/statuses")
			return {
				data: {
					active: ["downloading"],
					completed: ["completed"],
					failed: ["failed"],
				},
			};
		if (url === "/mesh/holds") return { data: { holds: [] } };
		if (url === "/downloads/stats")
			return { data: { configured: true, counts: {} } };
		if (url === "/downloads/torrents")
			return { data: { configured: true, torrents } };
		throw new Error(`unexpected ${url}`);
	});
}

describe("Activity page", () => {
	beforeEach(() => {
		vi.mocked(api.get).mockReset();
	});

	test("lists torrents in the client that no history row tracks", async () => {
		answer([HAND_ADDED, TRACKED]);
		renderWithClient(<ActivityPage />);

		expect(await screen.findByText("Hand-Added-Torrent")).toBeTruthy();
		// A torrent with a history row shows through the history list, not this one.
		expect(screen.queryByText("Tracked-Torrent")).toBeNull();
		expect(screen.queryByText("No Download Activity")).toBeNull();
	});

	test("shows the empty state when the client holds nothing either", async () => {
		answer([]);
		renderWithClient(<ActivityPage />);

		expect(await screen.findByText("No Download Activity")).toBeTruthy();
	});
});
