import { act, fireEvent, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import DownloadsPage from "@/app/downloads/page";
import { renderWithClient } from "../renderWithClient";

const listTorrents = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/downloads", () => ({
	listTorrents,
	getDownloadStats: vi.fn(async () => ({ configured: false })),
	getTransferHistory: vi.fn(async () => []),
	deleteTorrent: vi.fn(),
	addTorrent: vi.fn(),
	setTorrentShareLimits: vi.fn(),
	setTorrentSpeedLimits: vi.fn(),
	setGlobalSpeedLimits: vi.fn(),
	toggleAltSpeed: vi.fn(),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
const toast = vi.hoisted(() => ({
	success: vi.fn(),
	error: vi.fn(),
	warning: vi.fn(),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => toast,
}));
vi.mock("@/app/downloads/components/ConnectionSafetyBanner", () => ({
	default: () => null,
}));
const rendered = vi.hoisted(() => [] as string[]);
const request = vi.hoisted(() => vi.fn(async () => {}));
vi.mock("@/app/downloads/components/TorrentCard", () => ({
	default: ({ torrent, onAction }: any) => {
		rendered.push(torrent.hash);
		return (
			<button
				onClick={() =>
					onAction({
						id: "recheck",
						label: "Recheck",
						request,
						successMessage: "Rechecking",
					})
				}
			>
				{torrent.name} {torrent.progress}
			</button>
		);
	},
}));

const torrent = (hash: string, progress: number) => ({
	hash,
	name: `Torrent ${hash}`,
	progress,
	group: "downloading",
	state: "downloading",
});

beforeEach(() => {
	rendered.length = 0;
	listTorrents.mockResolvedValue({
		configured: true,
		torrents: [torrent("a", 1), torrent("b", 1)],
	});
});

test("a poll renders only the torrents that changed", async () => {
	const { queryClient } = renderWithClient(<DownloadsPage />);
	await screen.findByText("Torrent a 1");
	rendered.length = 0;
	listTorrents.mockResolvedValue({
		configured: true,
		torrents: [torrent("a", 1), torrent("b", 2)],
	});
	await act(() =>
		queryClient.invalidateQueries({ queryKey: ["downloads-torrents"] }),
	);
	await screen.findByText("Torrent b 2");
	expect(rendered).toEqual(["b"]);
});

test("a card's action still runs for its torrent", async () => {
	renderWithClient(<DownloadsPage />);
	fireEvent.click(await screen.findByText("Torrent b 1"));
	await vi.waitFor(() =>
		expect(toast.success).toHaveBeenCalledWith("Rechecking", {
			description: "Torrent b",
		}),
	);
	expect(request).toHaveBeenCalledTimes(1);
});
