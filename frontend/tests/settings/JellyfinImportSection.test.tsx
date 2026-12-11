import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import JellyfinImportSection, {
	ImportJob,
	methodSummary,
	suggestProfile,
} from "@/components/settings/JellyfinImportSection";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const profiles = [
	{ id: 7, name: "Anna", isKids: false, accountId: 1, accountName: "anna" },
	{ id: 8, name: "Kids", isKids: true, accountId: 1, accountName: "anna" },
	{ id: 9, name: "Main", isKids: false, accountId: 2, accountName: "ben" },
];

const counts = (matched: number, ambiguous: number, unmatched: number) => ({
	matched,
	ambiguous,
	unmatched,
});

const mapping = {
	jellyfinUserId: "u-anna",
	jellyfinUserName: "Anna",
	profileId: 7,
	profileName: "Anna",
	accountName: "anna",
};

function readyJob(): ImportJob {
	return {
		id: "job-1",
		status: "ready",
		stage: "Preview ready",
		progress: { done: 1, total: 1 },
		serverName: "Den",
		error: null,
		report: null,
		preview: {
			users: [
				{
					...mapping,
					counts: {
						movie: counts(3, 1, 1),
						episode: counts(2, 0, 0),
						track: counts(1, 0, 0),
					},
					totals: counts(6, 1, 1),
					methods: { tmdb: 4, path: 1, title: 1 },
					samples: {
						matched: [],
						ambiguous: [
							{
								name: "Crash (2004)",
								kind: "movie",
								method: "title",
								match: null,
								candidates: ["Crash (2004)", "Crash (2005)"],
								progress: "Watched",
							},
						],
						unmatched: [],
					},
				},
			],
		},
	};
}

function serve(job: ImportJob | null) {
	get.mockImplementation(async (url: string) => {
		if (url === "/settings/jellyfin/config")
			return {
				data: {
					url: "http://jellyfin:8096",
					path_mappings: [
						{ kinora_path: "/media", jellyfin_path: "/data" },
					],
				},
			};
		if (url === "/jellyfin-import/profiles") return { data: profiles };
		if (url === "/jellyfin-import/jobs/latest") return { data: job };
		throw new Error(`unexpected GET ${url}`);
	});
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
});

describe("Jellyfin import helpers", () => {
	test("a Jellyfin user is suggested the profile or account with the same name", () => {
		const user = {
			id: "u",
			name: "BEN",
			isAdmin: false,
			isDisabled: false,
		};
		expect(suggestProfile(user, profiles)).toBe(9);
		expect(suggestProfile({ ...user, name: "kids" }, profiles)).toBe(8);
		expect(suggestProfile({ ...user, name: "Zed" }, profiles)).toBe(0);
	});

	test("match methods read largest first with friendly names", () => {
		expect(methodSummary({ path: 1, tmdb: 4, title: 2 })).toBe(
			"TMDB id 4, title and year 2, file path 1",
		);
	});
});

describe("JellyfinImportSection", () => {
	test("connecting lists users with suggested profiles and the preview sends the mappings once", async () => {
		serve(null);
		post.mockImplementation(async (url: string) => {
			if (url === "/jellyfin-import/users")
				return {
					data: {
						serverName: "Den",
						version: "10.11.0",
						users: [
							{
								id: "u-anna",
								name: "Anna",
								isAdmin: true,
								isDisabled: false,
							},
							{
								id: "u-guest",
								name: "Guest",
								isAdmin: false,
								isDisabled: false,
							},
						],
					},
				};
			return { data: { ...readyJob(), status: "previewing" } };
		});
		renderWithClient(<JellyfinImportSection />);

		const url = await screen.findByLabelText("Server URL");
		await waitFor(() =>
			expect((url as HTMLInputElement).value).toBe(
				"http://jellyfin:8096",
			),
		);
		fireEvent.change(screen.getByLabelText("API key"), {
			target: { value: "secret-key" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Connect" }));

		expect(
			await screen.findByText("Connected to Den v10.11.0"),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Profile for Anna" })
				.textContent,
		).toContain("Anna (anna)");
		expect(
			screen.getByRole("button", { name: "Profile for Guest" })
				.textContent,
		).toContain("Don't import");
		expect(screen.getByDisplayValue("/data")).toBeTruthy();

		fireEvent.click(screen.getByRole("button", { name: "Preview" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/jellyfin-import/preview", {
				url: "http://jellyfin:8096",
				apiKey: "secret-key",
				mappings: [
					{
						jellyfinUserId: "u-anna",
						jellyfinUserName: "Anna",
						profileId: 7,
					},
				],
				pathMappings: [
					{ kinora_path: "/media", jellyfin_path: "/data" },
				],
			}),
		);
		expect(await screen.findByText("Preparing the preview")).toBeTruthy();
	});

	test("a ready preview shows its counts and samples and imports after confirming", async () => {
		serve(readyJob());
		post.mockResolvedValue({
			data: { ...readyJob(), status: "importing", stage: "Writing" },
		});
		renderWithClient(<JellyfinImportSection />);

		expect(
			await screen.findByText(
				"Matched by TMDB id 4, file path 1, title and year 1",
			),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Ambiguous (1)" }));
		expect(
			screen.getByText("Could be Crash (2004) or Crash (2005)"),
		).toBeTruthy();

		fireEvent.click(screen.getByRole("button", { name: "Import 6 items" }));
		fireEvent.click(screen.getByRole("button", { name: "Import" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/jellyfin-import/jobs/job-1/import",
			),
		);
		expect(await screen.findByText("Importing watch history")).toBeTruthy();
	});

	test("a finished import shows the report per user", async () => {
		serve({
			...readyJob(),
			status: "done",
			stage: "Import finished",
			report: {
				finishedAt: 0,
				users: [
					{
						...mapping,
						imported: {
							movie: 2,
							episode: 0,
							anime_episode: 1,
							track: 1,
						},
						unchanged: 3,
						removed: 0,
						profileMissing: false,
						skippedCounts: { ambiguous: 1, unmatched: 4 },
						samples: { imported: [], unchanged: [] },
						skipped: { ambiguous: [], unmatched: [] },
					},
				],
			},
		});
		renderWithClient(<JellyfinImportSection />);
		expect(
			await screen.findByText(
				"Imported 2 movies, 1 anime episode, 1 song",
			),
		).toBeTruthy();
		expect(screen.getByText("Import finished from Den")).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Skipped as not found (4)" }),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Start a new import" }),
		).toBeTruthy();
	});
});
