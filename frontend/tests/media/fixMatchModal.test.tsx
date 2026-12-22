import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import FixMatchModal from "@/components/FixMatchModal";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

const toast = vi.hoisted(() => ({
	success: vi.fn(),
	error: vi.fn(),
	info: vi.fn(),
}));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

function candidate(externalId: number, title: string, extra = {}) {
	return {
		externalId,
		title,
		originalTitle: title,
		year: 1998,
		overview: `${title} overview`,
		posterPath: "/poster.jpg",
		current: false,
		libraryId: null,
		...extra,
	};
}

const fromFile = {
	query: "The Quiet Harbor",
	candidates: [
		candidate(1, "Quiet Harbor", { current: true }),
		candidate(2, "The Quiet Harbor"),
		candidate(3, "Harbor", { libraryId: 90 }),
	],
};

const onClose = vi.fn();

function open() {
	return renderWithClient(
		<FixMatchModal
			mediaType="movie"
			mediaId={12}
			mediaTitle="Quiet Harbor"
			onClose={onClose}
		/>,
	);
}

const useButton = () =>
	screen.getByRole<HTMLButtonElement>("button", { name: "Use this title" });

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	onClose.mockReset();
	get.mockImplementation(async (_url: string, config?: unknown) => {
		const query = (config as { params?: { query?: string } } | undefined)
			?.params?.query;
		if (!query) return { data: fromFile };
		return { data: { query, candidates: [candidate(7, "Night Train")] } };
	});
});

describe("Fix match", () => {
	test("opens on titles found by the file's name and moves the item to the chosen one", async () => {
		post.mockResolvedValue({ data: { id: 12, title: "The Quiet Harbor" } });
		const { queryClient } = open();
		queryClient.setQueryData(["movie", "12"], {});
		queryClient.setQueryData(["movie-credits", "12"], {});
		queryClient.setQueryData(["movie-credits", "13"], {});
		const right = await screen.findByRole("radio", {
			name: /^The Quiet Harbor/,
		});
		expect(screen.getByRole<HTMLInputElement>("textbox").value).toBe(
			"The Quiet Harbor",
		);
		expect(useButton().disabled).toBe(true);
		// The current match and titles held by another item cannot be chosen.
		for (const note of [/Matched now/, /Already in your library/])
			expect(
				screen.getByRole<HTMLButtonElement>("radio", { name: note })
					.disabled,
			).toBe(true);

		fireEvent.click(right);
		expect(post).not.toHaveBeenCalled();
		fireEvent.click(useButton());
		await waitFor(() => expect(onClose).toHaveBeenCalled());
		expect(toast.success).toHaveBeenCalledWith(
			"Matched to The Quiet Harbor",
		);
		expect(post).toHaveBeenCalledWith("/library-match/movie/12", {
			externalId: 2,
		});
		const stale = (key: unknown[]) =>
			queryClient.getQueryState(key)?.isInvalidated;
		expect(stale(["movie", "12"])).toBe(true);
		expect(stale(["movie-credits", "12"])).toBe(true);
		expect(stale(["movie-credits", "13"])).toBe(false);
	});

	test("a typed name or link searches for that instead", async () => {
		open();
		fireEvent.click(
			await screen.findByRole("radio", { name: /^The Quiet Harbor/ }),
		);
		fireEvent.change(screen.getByRole("textbox"), {
			target: { value: "https://www.imdb.com/title/tt0111161/" },
		});
		await screen.findByRole("radio", { name: /^Night Train/ });
		expect(get).toHaveBeenLastCalledWith("/library-match/movie/12", {
			params: { query: "https://www.imdb.com/title/tt0111161/" },
		});
		// The earlier choice is not among the new results.
		expect(useButton().disabled).toBe(true);
	});

	test("a refusal shows its reason and keeps the dialog open", async () => {
		post.mockRejectedValue({
			response: { data: { detail: "That title is already in use." } },
		});
		open();
		fireEvent.click(
			await screen.findByRole("radio", { name: /^The Quiet Harbor/ }),
		);
		fireEvent.click(useButton());
		expect(
			await screen.findByText("That title is already in use."),
		).toBeTruthy();
		expect(onClose).not.toHaveBeenCalled();
	});

	test("a search that fails says why", async () => {
		get.mockRejectedValue({
			response: { data: { detail: "That link has no movie." } },
		});
		open();
		expect(await screen.findByText("That link has no movie.")).toBeTruthy();
	});
});
