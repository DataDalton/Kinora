import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import InteractiveSearchModal from "@/components/InteractiveSearchModal";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canDownload: () => true,
		hasPermission: () => true,
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	get.mockResolvedValue({ data: {} });
	post.mockResolvedValue({ data: { results: [], indexers: [] } });
});

function setup() {
	const queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false, gcTime: Infinity } },
	});
	const wrapper = ({ children }: { children: ReactNode }) => (
		<QueryClientProvider client={queryClient}>
			{children}
		</QueryClientProvider>
	);
	return { queryClient, wrapper };
}

const searchBox = () =>
	screen.getByPlaceholderText(
		"Search for releases, or paste a magnet / .torrent URL",
	) as HTMLInputElement;

describe("interactive search", () => {
	test("opening the modal starts from the query the parent passed", () => {
		const { wrapper } = setup();
		const props = {
			onClose: () => {},
			mediaType: "album" as const,
			mediaId: 12,
			mediaTitle: "Album Title",
			searchQuery: "Artist Name Album Title",
		};
		const { rerender } = render(
			<InteractiveSearchModal {...props} isOpen={false} />,
			{ wrapper },
		);
		rerender(<InteractiveSearchModal {...props} isOpen />);
		expect(searchBox().value).toBe("Artist Name Album Title");

		// A later open with a different query starts from that query.
		rerender(<InteractiveSearchModal {...props} isOpen={false} />);
		rerender(
			<InteractiveSearchModal
				{...props}
				isOpen
				searchQuery="Artist Name Track"
			/>,
		);
		expect(searchBox().value).toBe("Artist Name Track");
	});

	test("the search is cached under the item, episode and profile it was scored for", async () => {
		const { wrapper, queryClient } = setup();
		const props = {
			onClose: () => {},
			mediaType: "show" as const,
			mediaId: 12,
			mediaTitle: "Show",
			episodeId: 34,
			profileId: 56,
		};
		const { rerender } = render(
			<InteractiveSearchModal {...props} isOpen={false} />,
			{ wrapper },
		);
		rerender(<InteractiveSearchModal {...props} isOpen />);
		fireEvent.click(screen.getByRole("button", { name: /^Search$/ }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/search/interactive",
				expect.objectContaining({
					media_id: 12,
					episode_id: 34,
					profile_id: 56,
				}),
			),
		);
		const [query] = queryClient
			.getQueryCache()
			.findAll({ queryKey: ["interactive-search"] });
		expect(query.queryKey.slice(-3)).toEqual([12, 34, 56]);
	});
});
