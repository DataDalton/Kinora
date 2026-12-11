import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import { getWatchCollectionItems } from "@/lib/api/watch";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn() };
	return { default: client, api: client };
});

const get = vi.mocked(api.get);

function cards(from: number, count: number) {
	return Array.from({ length: count }, (_, index) => ({
		mediaType: "movie",
		id: from + index,
		title: `Movie ${from + index}`,
		playable: true,
	}));
}

beforeEach(() => {
	get.mockReset();
});

describe("collection items", () => {
	test("reads every page the server reports", async () => {
		get.mockImplementation(async (_url: string, config?: unknown) => {
			const offset =
				(config as { params?: { offset?: number } })?.params?.offset ??
				0;
			if (offset === 0)
				return {
					data: {
						collection: { id: 4, name: "Action" },
						items: cards(1, 200),
						more: true,
					},
				};
			return {
				data: {
					collection: { id: 4, name: "Action" },
					items: cards(201, 30),
					more: false,
				},
			};
		});
		const result = await getWatchCollectionItems(4);
		expect(result.items).toHaveLength(230);
		expect(result.collection?.name).toBe("Action");
		expect(get).toHaveBeenCalledTimes(2);
		expect(get).toHaveBeenLastCalledWith("/watch/collections/4/items", {
			params: { offset: 200, limit: 200 },
		});
	});
});
