import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { getTorrentDetail, tryNextRelease } from "@/lib/api/downloads";
import TorrentCard from "@/app/downloads/components/TorrentCard";
import type { Torrent } from "@/types/downloads";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api/downloads", () => ({
	pauseTorrent: vi.fn(),
	resumeTorrent: vi.fn(),
	recheckTorrent: vi.fn(),
	reannounceTorrent: vi.fn(),
	setForceStart: vi.fn(),
	setSuperSeeding: vi.fn(),
	setSequentialDownload: vi.fn(),
	queueAction: vi.fn(),
	getTorrentDetail: vi.fn(),
	tryNextRelease: vi.fn(),
}));

const TORRENT = {
	hash: "abc",
	name: "Big.Buck.Bunny.2008.1080p",
	state: "seeding",
	group: "seeding",
	progress: 1,
	download_speed: 0,
	upload_speed: 0,
	downloaded: 0,
	uploaded: 0,
	size: 1024,
	seeders: 0,
	leechers: 0,
	ratio: 1,
	eta: null,
	save_path: null,
	category: "movie",
	tags: null,
	added_on: null,
	completion_on: null,
	ratio_limit: -2,
	seeding_time: 0,
	seeding_time_limit: -2,
	inactive_seeding_time_limit: -2,
	force_start: false,
	super_seeding: false,
	sequential_download: false,
	availability: 1,
	num_complete: 1,
	num_incomplete: 0,
	dl_limit: 0,
	up_limit: 0,
	last_activity: null,
	tracker: null,
	media_id: null,
	media_type: null,
	media_title: null,
	indexer: null,
	quality: null,
	download_status: null,
	validation_step: null,
	validation_report: null,
	stalled: false,
} as unknown as Torrent;

const onEditShareLimits = vi.fn();

function renderCard() {
	renderWithClient(
		<TorrentCard
			torrent={TORRENT}
			canControl
			onAction={vi.fn()}
			onDelete={vi.fn()}
			onEditShareLimits={onEditShareLimits}
			onEditSpeedLimits={vi.fn()}
		/>,
	);
}

const piecesShown = () => screen.queryByText("Pieces") !== null;

beforeEach(() => {
	vi.mocked(getTorrentDetail).mockResolvedValue({
		piece_states: [],
		files: [],
	} as never);
	onEditShareLimits.mockReset();
});

describe("TorrentCard", () => {
	test("clicking the name opens the details and clicking again closes them", () => {
		renderCard();
		expect(piecesShown()).toBe(false);
		fireEvent.click(screen.getByText(TORRENT.name));
		expect(piecesShown()).toBe(true);
		fireEvent.click(screen.getByText(TORRENT.name));
		expect(piecesShown()).toBe(false);
	});

	test("the expand button toggles once", () => {
		renderCard();
		fireEvent.click(screen.getByRole("button", { name: "Expand" }));
		expect(piecesShown()).toBe(true);
	});

	test("control buttons do their own action without opening the details", () => {
		renderCard();
		fireEvent.click(screen.getByRole("button", { name: "Seed limits" }));
		expect(onEditShareLimits).toHaveBeenCalledTimes(1);
		expect(piecesShown()).toBe(false);
	});
});

describe("a stalled download", () => {
	const renderTorrent = (stalled: boolean, onAction = vi.fn()) => {
		renderWithClient(
			<TorrentCard
				torrent={{ ...TORRENT, state: "downloading", stalled }}
				canControl
				onAction={onAction}
				onDelete={vi.fn()}
				onEditShareLimits={vi.fn()}
				onEditSpeedLimits={vi.fn()}
			/>,
		);
		return onAction;
	};

	test("offers the next release only while it is stalled", () => {
		renderTorrent(false);
		expect(screen.queryByText("Try next release")).toBeNull();
	});

	test("asks before giving up on the release", async () => {
		const onAction = renderTorrent(true);
		fireEvent.click(
			screen.getByRole("button", { name: "Try next release" }),
		);
		expect(onAction).not.toHaveBeenCalled();
		const dialog = screen.getByRole("dialog");
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Try next release" }),
		);
		expect(onAction).toHaveBeenCalledTimes(1);
		await onAction.mock.calls[0][0].request();
		expect(tryNextRelease).toHaveBeenCalledWith("abc");
	});
});
