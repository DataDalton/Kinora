import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import type { PublicClip } from "@/lib/api/playerExtras";

vi.mock("next/navigation", () => ({
	useParams: () => ({ token: "abc" }),
}));
vi.mock("@/lib/api/playerExtras", async (importOriginal) => {
	const actual =
		await importOriginal<typeof import("@/lib/api/playerExtras")>();
	return { ...actual, getPublicClip: vi.fn() };
});

import PublicClipPage from "@/app/clip/[token]/page";
import { getPublicClip } from "@/lib/api/playerExtras";

function clip(overrides: Partial<PublicClip>): PublicClip {
	return {
		id: 1,
		title: "Best scene",
		itemTitle: "Movie",
		showTitle: null,
		episodeCode: null,
		duration: 20,
		status: "queued",
		fileUrl: null,
		expiresAt: "2026-12-10T00:00:00Z",
		...overrides,
	};
}

describe("the public clip page", () => {
	test("says a failed clip could not be cut", async () => {
		vi.mocked(getPublicClip).mockResolvedValue(clip({ status: "failed" }));
		render(<PublicClipPage />);
		expect(
			await screen.findByText("This clip could not be cut."),
		).toBeTruthy();
		expect(screen.queryByText(/still being cut/)).toBeNull();
	});

	test("says a queued clip is still being cut", async () => {
		vi.mocked(getPublicClip).mockResolvedValue(clip({ status: "queued" }));
		render(<PublicClipPage />);
		expect(await screen.findByText(/still being cut/)).toBeTruthy();
	});
});
