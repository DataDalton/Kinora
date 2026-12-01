import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import DownloadHistoryPanel from "@/components/DownloadHistoryPanel";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const get = vi.mocked(api.get);

// A download whose import failed, which offers retry import and both blocklist actions.
const IMPORT_FAILED = {
	id: 11,
	media_type: "movie",
	item_url: "/movies/4",
	media_id: 4,
	episode_id: null,
	torrent_hash: "a".repeat(40),
	torrent_title: "Some.Movie.2020.1080p",
	indexer: "Indexer",
	indexer_page_url: null,
	quality: "1080p",
	source: null,
	size: 1024,
	status: "import_failed",
	progress: 100,
	was_upgrade: false,
	started_at: "2026-01-01T00:00:00Z",
	completed_at: null,
	error_message: "No video file found",
};

beforeEach(() => {
	granted.clear();
	get.mockReset();
	get.mockResolvedValue({ data: [IMPORT_FAILED] });
});

describe("download history actions", () => {
	test("a user with download management sees retry import and blocklist", async () => {
		granted.add("system.downloads");
		renderWithClient(
			<DownloadHistoryPanel
				mediaType="movie"
				mediaId={4}
				defaultExpanded
			/>,
		);
		expect(await screen.findByText("Retry import")).toBeTruthy();
		expect(screen.getByText("Blocklist")).toBeTruthy();
		expect(screen.getByText("Blocklist & search")).toBeTruthy();
	});

	test("a movies.manage user without download management sees no actions", async () => {
		granted.add("movies.manage");
		renderWithClient(
			<DownloadHistoryPanel
				mediaType="movie"
				mediaId={4}
				defaultExpanded
			/>,
		);
		await screen.findByText("No video file found");
		expect(screen.queryByText("Retry import")).toBeNull();
		expect(screen.queryByText("Blocklist")).toBeNull();
		expect(screen.queryByText("Blocklist & search")).toBeNull();
	});
});
