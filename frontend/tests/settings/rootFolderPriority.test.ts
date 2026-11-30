import { describe, expect, test } from "vitest";
import { priorityUpdates } from "@/components/settings/RootFoldersSection";

describe("root folder priority moves", () => {
	test("folders sharing a priority still change order", () => {
		const folders = [
			{ id: 1, priority: 0 },
			{ id: 2, priority: 0 },
			{ id: 3, priority: 0 },
		];
		// Folder 2 moves to the top and already holds priority 0, so only the others are written.
		expect(priorityUpdates(folders, 1, 0)).toEqual([
			{ id: 1, priority: 1 },
			{ id: 3, priority: 2 },
		]);
	});

	test("gaps between priorities cannot put the moved folder out of order", () => {
		const folders = [
			{ id: 1, priority: 10 },
			{ id: 2, priority: 20 },
			{ id: 3, priority: 30 },
		];
		const updates = priorityUpdates(folders, 2, 1);
		const priority = new Map(folders.map((f) => [f.id, f.priority]));
		for (const update of updates) priority.set(update.id, update.priority);
		const order = [...priority.entries()]
			.sort((a, b) => a[1] - b[1])
			.map(([id]) => id);
		expect(order).toEqual([1, 3, 2]);
	});
});
