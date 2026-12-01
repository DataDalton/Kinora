import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import { getRootFolders, updateRootFolder } from "@/lib/api/root-folders";
import { parsePriority } from "@/components/settings/RootFoldersSection";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), put: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const put = vi.mocked(api.put);

const FOLDER = {
	id: 2,
	media_type: "movies",
	name: "Movies",
	root_path: "/media/movies",
	download_path: "/media/downloads",
	priority: 0,
	fill_threshold_percent: null,
	fill_threshold_gb: null,
	is_active: true,
	is_default: true,
};

beforeEach(() => {
	get.mockReset();
	put.mockReset();
	get.mockResolvedValue({ data: [FOLDER] });
	put.mockResolvedValue({ data: FOLDER });
});

describe("root folder requests", () => {
	test("the list filter is sent as media_type", async () => {
		await getRootFolders("shows");
		expect(get).toHaveBeenCalledWith("/root-folders", {
			params: { media_type: "shows" },
		});
	});

	test("the default flag from the response is kept", async () => {
		const [folder] = await getRootFolders();
		expect(folder.isDefault).toBe(true);
	});

	test("thresholds switched off are sent as null", async () => {
		await updateRootFolder(2, {
			fillThresholdPercent: null,
			fillThresholdGb: null,
		});
		expect(put).toHaveBeenCalledWith("/root-folders/2", {
			fill_threshold_percent: null,
			fill_threshold_gb: null,
		});
	});

	test("fields left undefined are not sent", async () => {
		await updateRootFolder(2, { priority: 4 });
		expect(put).toHaveBeenCalledWith("/root-folders/2", { priority: 4 });
	});
});

describe("parsePriority", () => {
	test("an emptied or invalid field becomes zero", () => {
		expect(parsePriority("")).toBe(0);
		expect(parsePriority("abc")).toBe(0);
		expect(parsePriority("-3")).toBe(0);
		expect(parsePriority("5")).toBe(5);
	});
});
