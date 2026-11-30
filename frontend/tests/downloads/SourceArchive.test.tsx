import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { listSources } from "@/lib/api/downloads";
import SourceArchivePage from "@/app/downloads/sources/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api/downloads", () => ({
	listSources: vi.fn(),
	reAddSource: vi.fn(),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const MAGNET = "magnet:?xt=urn:btih:dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c";

beforeEach(() => {
	vi.mocked(listSources).mockResolvedValue([
		{
			id: 1,
			torrent_title: "Big.Buck.Bunny.2008.1080p",
			media_type: "movie",
			media_id: 3,
			indexer: "YTS",
			quality: "1080p",
			status: "completed",
			magnet_link: MAGNET,
			torrent_url: "https://example.org/big-buck-bunny.torrent",
			info_hash: "dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c",
			indexer_page_url: null,
			torrent_hash: null,
			created_at: "2026-11-29T12:00:00",
		},
	]);
});

describe("Source archive", () => {
	test("clicking a release shows its magnet, torrent URL and hash with copy buttons", async () => {
		renderWithClient(<SourceArchivePage />);
		const title = await screen.findByText("Big.Buck.Bunny.2008.1080p");
		expect(screen.queryByText(MAGNET)).toBeNull();

		fireEvent.click(title);
		expect(screen.getByText(MAGNET)).toBeTruthy();
		expect(
			screen.getByText("https://example.org/big-buck-bunny.torrent"),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Copy magnet link" }),
		).toBeTruthy();
		expect(
			screen.getByRole("link", { name: "Open torrent url" }),
		).toBeTruthy();
		// A field the release does not have is left out.
		expect(screen.queryByText("Indexer page")).toBeNull();

		fireEvent.click(title);
		expect(screen.queryByText(MAGNET)).toBeNull();
	});

	test("re-adding does not open the details", async () => {
		renderWithClient(<SourceArchivePage />);
		await screen.findByText("Big.Buck.Bunny.2008.1080p");
		fireEvent.click(screen.getByRole("button", { name: /Re-add/ }));
		expect(screen.queryByText(MAGNET)).toBeNull();
	});
});
