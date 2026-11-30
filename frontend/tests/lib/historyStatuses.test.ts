import { describe, expect, test } from "vitest";
import { groupDownloads } from "@/lib/historyStatuses";

describe("groupDownloads", () => {
	const downloads = [
		{ id: 1, status: "pending" },
		{ id: 2, status: "downloading" },
		{ id: 3, status: "completed" },
		{ id: 4, status: "import_failed" },
	];

	test("uses the groups the backend sends, so pending downloads show as active", () => {
		const groups = groupDownloads(downloads, {
			active: ["pending", "downloading", "processing"],
			completed: ["completed"],
			failed: ["failed", "import_failed"],
		});
		expect(groups.active.map((d) => d.id)).toEqual([1, 2]);
		expect(groups.completed.map((d) => d.id)).toEqual([3]);
		expect(groups.failed.map((d) => d.id)).toEqual([4]);
	});

	test("every group is empty before the groups load", () => {
		expect(groupDownloads(downloads, undefined).active).toEqual([]);
	});
});
