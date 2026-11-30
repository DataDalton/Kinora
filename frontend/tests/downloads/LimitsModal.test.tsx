import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import LimitsModal from "@/app/downloads/components/LimitsModal";
import type { Torrent } from "@/types/downloads";
import { renderWithClient } from "../renderWithClient";

function torrentWith(limits: Partial<Torrent>): Torrent {
	return {
		hash: "abc",
		name: "Big.Buck.Bunny",
		ratio_limit: -2,
		seeding_time_limit: -2,
		inactive_seeding_time_limit: -2,
		dl_limit: 0,
		up_limit: 0,
		...limits,
	} as Torrent;
}

describe("LimitsModal share limits", () => {
	test("a torrent following the global limits opens on Global default and saves it unchanged", async () => {
		const onSubmitShare = vi.fn().mockResolvedValue(undefined);
		renderWithClient(
			<LimitsModal
				mode="share"
				torrent={torrentWith({
					ratio_limit: -2,
					seeding_time_limit: -1,
				})}
				onClose={vi.fn()}
				onSubmitShare={onSubmitShare}
			/>,
		);
		expect(
			screen.getAllByRole("button", { name: /Ratio/ })[0].textContent,
		).toContain("Global default");
		fireEvent.click(screen.getByRole("button", { name: /^Save/ }));
		await waitFor(() => expect(onSubmitShare).toHaveBeenCalledTimes(1));
		expect(onSubmitShare.mock.calls[0][0]).toEqual({
			ratio_limit: -2,
			seeding_time_limit: -1,
			inactive_seeding_time_limit: -2,
		});
	});
});
