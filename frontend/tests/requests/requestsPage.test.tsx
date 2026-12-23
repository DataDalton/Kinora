import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import RequestsPage from "@/app/requests/page";
import { api } from "@/lib/api";
import { denyRequest, getRequests } from "@/lib/api/requests";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt, src }: { alt: string; src: string }) => (
		<img alt={alt} src={src} />
	),
}));
vi.mock("@/lib/api/requests", () => ({
	getRequests: vi.fn(),
	approveRequest: vi.fn(),
	denyRequest: vi.fn(async () => ({})),
	cancelRequest: vi.fn(),
	getRequestCounts: vi.fn(async () => ({
		pending: 1,
		approved: 1,
		denied: 0,
		cancelled: 1,
		total: 3,
	})),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ canApprove: () => true }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));

const request = {
	id: 1,
	userId: 2,
	username: "sam",
	mediaType: "movie",
	externalId: 5,
	title: "Harbor",
	posterPath: "/harbor.jpg",
	status: "pending",
	requestedAt: "2026-01-01T00:00:00Z",
};
const REQUESTS = [
	request,
	{
		...request,
		id: 2,
		title: "Lights",
		status: "approved",
		createdMediaId: 44,
	},
	{ ...request, id: 3, title: "Withdrawn", status: "cancelled" },
];

beforeEach(() => {
	vi.mocked(denyRequest).mockClear();
	vi.mocked(getRequests).mockReset();
	vi.mocked(getRequests).mockResolvedValue(REQUESTS as any);
	vi.mocked(api.get).mockImplementation(async (url: string) =>
		url === "/media-types/"
			? {
					data: {
						scopes: [],
						media_types: [
							{
								key: "movie",
								label: "Movie",
								path: "/movies/{id}",
							},
						],
					},
				}
			: { data: { id: 1, username: "admin" } },
	);
});

describe("requests page", () => {
	test("shows the posters and links an approved request to its title", async () => {
		renderWithClient(<RequestsPage />);
		const poster = await screen.findByAltText("Harbor");
		expect(poster.getAttribute("src")).toBe(
			"https://image.tmdb.org/t/p/w500/harbor.jpg",
		);
		const links = await screen.findAllByRole("link", {
			name: "Open in Library",
		});
		expect(links.map((link) => link.getAttribute("href"))).toEqual([
			"/movies/44",
		]);
	});

	test("denying asks first", async () => {
		renderWithClient(<RequestsPage />);
		fireEvent.click(await screen.findByRole("button", { name: "Deny" }));
		const dialog = await screen.findByRole("dialog");
		expect(dialog.textContent).toContain("Harbor");
		expect(denyRequest).not.toHaveBeenCalled();
		fireEvent.click(within(dialog).getByText("Cancel"));
		expect(denyRequest).not.toHaveBeenCalled();

		fireEvent.click(screen.getByRole("button", { name: "Deny" }));
		fireEvent.click(
			within(await screen.findByRole("dialog")).getByRole("button", {
				name: /Deny/,
			}),
		);
		await waitFor(() =>
			expect(denyRequest).toHaveBeenCalledWith(1, undefined),
		);
	});

	test("cancelled requests have their own tab", async () => {
		renderWithClient(<RequestsPage />);
		await screen.findByAltText("Withdrawn");
		fireEvent.click(screen.getByRole("button", { name: /^Cancelled/ }));
		await waitFor(() =>
			expect(getRequests).toHaveBeenLastCalledWith("cancelled"),
		);
	});

	test("a failed load says so with a retry", async () => {
		vi.mocked(getRequests).mockRejectedValue(new Error("no answer"));
		renderWithClient(<RequestsPage />);
		expect(
			await screen.findByText("Couldn't load the requests"),
		).toBeTruthy();
		vi.mocked(getRequests).mockResolvedValue(REQUESTS as any);
		fireEvent.click(screen.getByText("Retry"));
		expect(await screen.findByAltText("Harbor")).toBeTruthy();
	});
});
