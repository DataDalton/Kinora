import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import TranscodingPage from "@/app/transcoding/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const get = vi.mocked(api.get);

interface Job {
	id: number;
	status: string;
	mediaTitle: string;
	progress: number;
}
let jobs: Job[] = [];
// The offset of every page of jobs that was read.
const requests: number[] = [];

const job = (id: number, status = "completed", progress = 100): Job => ({
	id,
	status,
	mediaTitle: `Film ${id}`,
	progress,
});

beforeEach(() => {
	requests.length = 0;
	window.history.replaceState(null, "", "/transcoding");
	vi.mocked(api.post).mockResolvedValue({ data: {} });
	get.mockImplementation((async (url: string, config?: any) => {
		if (url !== "/transcoding/jobs/page") return { data: [] };
		const { limit, offset } = config.params;
		requests.push(offset);
		return {
			data: {
				items: jobs.slice(offset, offset + limit),
				total: jobs.length,
			},
		};
	}) as never);
});

describe("transcoding jobs", () => {
	test("every finished job is reachable through the pages", async () => {
		jobs = Array.from({ length: 120 }, (_, index) => job(120 - index));
		renderWithClient(<TranscodingPage />);
		await screen.findByText("Film 120");
		expect(screen.getByText("120 total jobs")).toBeTruthy();
		expect(screen.queryByText("Film 1")).toBeNull();
		fireEvent.click(screen.getByText("Next"));
		expect(await screen.findByText("Film 70")).toBeTruthy();
		fireEvent.click(screen.getByText("Next"));
		expect(await screen.findByText("Film 1")).toBeTruthy();
		expect(screen.getByText("Page 3 of 3")).toBeTruthy();
		expect(requests).toEqual([0, 50, 100]);
	});

	test("the last page takes the place of one that is gone", async () => {
		jobs = Array.from({ length: 51 }, (_, index) => job(51 - index));
		const { queryClient } = renderWithClient(<TranscodingPage />);
		await screen.findByText("Film 51");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Film 1");
		jobs = jobs.slice(0, 50);
		await queryClient.invalidateQueries({
			queryKey: ["transcoding-jobs"],
		});
		expect(await screen.findByText("Film 51")).toBeTruthy();
		expect(await screen.findByText("50 total jobs")).toBeTruthy();
	});

	test("a running job is followed until it ends", async () => {
		jobs = [job(2, "processing", 10), job(1)];
		renderWithClient(<TranscodingPage />);
		await screen.findByText("10.0%");
		jobs = [job(2, "processing", 55), job(1)];
		await screen.findByText("55.0%", undefined, { timeout: 4000 });
		expect(screen.getByText("Film 1")).toBeTruthy();

		jobs = [job(2), job(1)];
		await waitFor(
			() => expect(screen.getAllByText("completed")).toHaveLength(2),
			{ timeout: 4000 },
		);
		expect(within(document.body).queryByTitle("Cancel job")).toBeNull();
		// With nothing running the page is no longer read at the short interval.
		const settled = requests.length;
		await new Promise((resolve) => setTimeout(resolve, 2500));
		expect(requests).toHaveLength(settled);
	}, 15000);
});
