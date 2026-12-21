import { expect, test, vi } from "vitest";
import { withCleanup } from "@/lib/withCleanup";

test("cleans up after the work and passes its result on", async () => {
	const order: string[] = [];
	const result = await withCleanup(
		async () => {
			order.push("work");
			return 7;
		},
		() => order.push("cleanup"),
	);
	expect(result).toBe(7);
	expect(order).toEqual(["work", "cleanup"]);
});

test("cleans up when the work fails and passes the failure on", async () => {
	const cleanup = vi.fn();
	await expect(
		withCleanup(async () => {
			throw new Error("no");
		}, cleanup),
	).rejects.toThrow("no");
	expect(cleanup).toHaveBeenCalledTimes(1);
});
