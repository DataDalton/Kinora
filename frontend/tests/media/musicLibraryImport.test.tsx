import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import LibraryImportModal from "@/components/LibraryImportModal";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

// The catalog GET /media-types/ serves. Music is a library scope, and its media types are
// artist, album and track, so no media type has the key music.
const catalog = {
	media_types: [
		{ key: "album", scope: "music", scope_label: "Music" },
		{ key: "movie", scope: "movies", scope_label: "Movies" },
	],
	scopes: [
		{ id: "music", label: "Music", path: "/music", search_type: "music" },
	],
};

const profiles = [
	{ id: 3, name: "Lossless" },
	{ id: 4, name: "Portable" },
];

const file = (name: string, track: number) => ({
	file_path: `/imports/Artist/Record/${name}`,
	file_name: name,
	artist: "Artist",
	album: "Record",
	track,
	title: name,
});

const matchedAlbum = {
	key: "first",
	artist: "Artist",
	album: "Record",
	year: 2015,
	folder: "/imports/Artist/Record",
	files: [file("01 - One.flac", 1), file("02 - Stray.flac", 2)],
	match: {
		deezer_id: 11,
		title: "Record",
		artist_name: "Artist",
		cover: "https://cdn-images.dzcdn.net/cover.jpg",
		year: 2015,
		nb_tracks: 3,
	},
	alternatives: [
		{ deezer_id: 12, title: "Record (Deluxe)", artist_name: "Artist" },
	],
	matched_track_count: 1,
	total_track_count: 3,
	unmatched_files: ["/imports/Artist/Record/02 - Stray.flac"],
	match_error: null,
};

const unmatchedAlbum = {
	key: "second",
	artist: null,
	album: "Mystery",
	year: null,
	folder: "/imports/Mystery",
	files: [file("track.flac", 1)],
	match: null,
	alternatives: [],
	matched_track_count: 0,
	total_track_count: 0,
	unmatched_files: ["/imports/Mystery/track.flac"],
	match_error: null,
};

const scanResult = {
	scanned_count: 3,
	skipped_count: 4,
	album_count: 2,
	matched_count: 1,
	unmatched_count: 1,
	albums: [matchedAlbum, unmatchedAlbum],
};

const progress = {
	files_total: 3,
	files_scanned: 3,
	albums_total: 2,
	albums_matched: 2,
	files_imported: 0,
	files_processed: 0,
};

function job(id: number, kind: string, status: string, fields = {}) {
	return {
		id,
		kind,
		status,
		cancel_requested: false,
		progress,
		result: null,
		error: null,
		...fields,
	};
}

const importResult = {
	success_count: 1,
	failed_count: 0,
	skipped_count: 1,
	imported_items: [],
	failed_items: [],
	skipped_items: [
		{
			file: "/imports/Artist/Record/02 - Stray.flac",
			reason: "No track of the matched album fits this file",
		},
	],
	cancelled: false,
};

// Jobs the mocked GET /library-import/jobs/{id} answers with, each read in turn.
let jobAnswers: Record<string, object[]> = {};

function answerJob(id: number, ...answers: object[]) {
	jobAnswers[String(id)] = answers;
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	jobAnswers = {};
	answerJob(1, job(1, "music_scan", "completed", { result: scanResult }));
	answerJob(2, job(2, "music_import", "completed", { result: importResult }));
	get.mockImplementation(async (url: string) => {
		if (url === "/media-types/") return { data: catalog };
		if (url === "/media-profiles/") return { data: profiles };
		const jobMatch = url.match(/^\/library-import\/jobs\/(\d+)$/);
		if (jobMatch) {
			const answers = jobAnswers[jobMatch[1]];
			return { data: answers.length > 1 ? answers.shift() : answers[0] };
		}
		return { data: [] };
	});
	post.mockImplementation(async (url: string) => {
		if (url === "/library-import/music/scan")
			return { data: { job_id: 1 } };
		if (url === "/library-import/music/import")
			return { data: { job_id: 2 } };
		throw new Error(`unexpected ${url}`);
	});
});

function renderModal() {
	const rendered = renderWithClient(
		<LibraryImportModal isOpen onClose={() => {}} mediaType="music" />,
	);
	fireEvent.change(screen.getByPlaceholderText("/path/to/existing/media"), {
		target: { value: "/imports" },
	});
	fireEvent.change(screen.getByPlaceholderText("/media/music"), {
		target: { value: "/media/music" },
	});
	return rendered;
}

async function scanToReview() {
	renderModal();
	fireEvent.click(screen.getByText("Scan Directory"));
	await screen.findByText("Found 1 matched albums");
}

describe("music library import", () => {
	test("the title names the music library", async () => {
		renderModal();
		expect(await screen.findByText("Import Music Library")).toBeTruthy();
	});

	test("the setup offers monitoring off by default and hides the video only option", () => {
		renderModal();
		expect(screen.queryByText("Skip sample and trailer files")).toBeNull();
		const albums = screen.getByLabelText(/Monitor imported albums/);
		const artists = screen.getByLabelText(
			/Monitor imported artists for new releases/,
		);
		expect((albums as HTMLInputElement).checked).toBe(false);
		expect((artists as HTMLInputElement).checked).toBe(false);
	});

	test("the scan runs as a job and its result opens the review", async () => {
		await scanToReview();
		expect(post).toHaveBeenCalledWith("/library-import/music/scan", {
			directory_path: "/imports",
			recursive: true,
		});
		expect(get).toHaveBeenCalledWith("/library-import/jobs/1");
	});

	test("a running scan shows its progress and can be cancelled", async () => {
		answerJob(
			1,
			job(1, "music_scan", "running", {
				progress: { ...progress, files_scanned: 1, albums_total: 0 },
			}),
			job(1, "music_scan", "cancelled"),
		);
		post.mockImplementation(async (url: string) => {
			if (url === "/library-import/music/scan")
				return { data: { job_id: 1 } };
			if (url === "/library-import/jobs/1/cancel")
				return { data: job(1, "music_scan", "running") };
			throw new Error(`unexpected ${url}`);
		});
		renderModal();
		fireEvent.click(screen.getByText("Scan Directory"));
		const bar = await screen.findByRole("progressbar", {
			name: "Files scanned",
		});
		expect(bar.getAttribute("aria-valuenow")).toBe("1");
		expect(screen.getByText("1 of 3")).toBeTruthy();
		fireEvent.click(screen.getByText("Cancel Scan"));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/library-import/jobs/1/cancel"),
		);
		await screen.findByText("The scan was cancelled", undefined, {
			timeout: 3000,
		});
		expect(screen.getByText("Scan Directory")).toBeTruthy();
	});

	test("an album already in the library is flagged and left out of the selection", async () => {
		const ownedAlbum = {
			...matchedAlbum,
			key: "owned",
			album: "Owned",
			in_library: true,
		};
		answerJob(
			1,
			job(1, "music_scan", "completed", {
				result: {
					...scanResult,
					albums: [matchedAlbum, ownedAlbum],
				},
			}),
		);
		renderModal();
		fireEvent.click(screen.getByText("Scan Directory"));
		await screen.findByText("Found 2 matched albums");

		expect(screen.getByText("Already in library")).toBeTruthy();
		expect(
			screen.getByText("1 albums are already in the library"),
		).toBeTruthy();
		const owned = screen.getByLabelText("Include Owned");
		expect((owned as HTMLInputElement).checked).toBe(false);
		expect(screen.getByText("Import 1 Albums")).toBeTruthy();

		// Select All covers only the albums not in the library yet.
		fireEvent.click(screen.getByLabelText("Include Record"));
		fireEvent.click(screen.getByText("Select All"));
		expect(screen.getByText("Import 1 Albums")).toBeTruthy();
		expect((owned as HTMLInputElement).checked).toBe(false);

		// It can still be chosen by hand.
		fireEvent.click(owned);
		expect(screen.getByText("Import 2 Albums")).toBeTruthy();
	});

	test("the review lists each album with its match and track count", async () => {
		await scanToReview();
		expect(screen.getByText("1 albums could not be matched")).toBeTruthy();
		expect(
			screen.getByText("4 files are already in the library"),
		).toBeTruthy();
		expect(screen.getByText("1 of 3 matched")).toBeTruthy();
		expect(screen.getAllByText("Artist (2015)")).toHaveLength(2);
		expect(screen.getByText("No match found")).toBeTruthy();
		expect(screen.getByText("1 files match no track")).toBeTruthy();

		const included = screen.getByLabelText("Include Record");
		const unmatched = screen.getByLabelText("Include Mystery");
		expect((included as HTMLInputElement).checked).toBe(true);
		expect((unmatched as HTMLInputElement).disabled).toBe(true);
		expect(screen.getByText("Import 1 Albums")).toBeTruthy();

		fireEvent.click(included);
		expect(
			(screen.getByText("Import 0 Albums") as HTMLButtonElement).disabled,
		).toBe(true);
		fireEvent.click(screen.getByText("Select All"));
		expect(screen.getByText("Import 1 Albums")).toBeTruthy();
	});

	test("choosing an alternative rematches the album", async () => {
		post.mockImplementation(async (url: string, body: any) => {
			if (url === "/library-import/music/scan")
				return { data: { job_id: 1 } };
			if (url === "/library-import/music/match") {
				expect(body.deezer_album_id).toBe(12);
				return {
					data: {
						...matchedAlbum,
						key: "server",
						match: {
							deezer_id: 12,
							title: "Record (Deluxe)",
							artist_name: "Artist",
							year: 2016,
						},
						alternatives: [],
						matched_track_count: 2,
						total_track_count: 5,
						unmatched_files: [],
					},
				};
			}
			throw new Error(`unexpected ${url}`);
		});
		await scanToReview();
		fireEvent.click(screen.getByText("Change Match"));
		fireEvent.click(screen.getByText("Record (Deluxe)"));
		await screen.findByText("2 of 5 matched");
		expect(screen.getByText("Artist (2016)")).toBeTruthy();
		// The old match becomes an alternative of the album.
		fireEvent.click(screen.getByText("Change Match"));
		const alternatives = screen.getByPlaceholderText("Search Deezer albums")
			.parentElement!.parentElement!;
		expect(
			within(alternatives).getAllByText("Record").length,
		).toBeGreaterThan(0);
	});

	test("an unmatched album can be matched by searching", async () => {
		const answerGet = get.getMockImplementation()!;
		get.mockImplementation(async (url: string, config?: any) => {
			if (url === "/library-import/music/search")
				return {
					data: [{ deezer_id: 30, title: "Mystery Found" }],
				};
			return answerGet(url, config);
		});
		post.mockImplementation(async (url: string) => {
			if (url === "/library-import/music/scan")
				return { data: { job_id: 1 } };
			return {
				data: {
					...unmatchedAlbum,
					match: { deezer_id: 30, title: "Mystery Found" },
					matched_track_count: 1,
					total_track_count: 1,
					unmatched_files: [],
				},
			};
		});
		await scanToReview();
		fireEvent.click(screen.getByText("Find Match"));
		fireEvent.click(screen.getByLabelText("Search"));
		fireEvent.click(await screen.findByText("Mystery Found"));
		await screen.findByText("1 of 1 matched");
		expect(get).toHaveBeenCalledWith("/library-import/music/search", {
			params: { query: "Mystery" },
		});
		expect(screen.getByText("Import 2 Albums")).toBeTruthy();
	});

	test("the import sends the scanned directory, the profile and the monitoring choices", async () => {
		const { queryClient } = renderModal();
		const invalidate = vi.spyOn(queryClient, "invalidateQueries");
		fireEvent.click(
			screen.getByLabelText(/Monitor imported artists for new releases/),
		);
		fireEvent.click(screen.getByRole("button", { name: "Media Profile" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "Lossless" }),
		);
		fireEvent.click(screen.getByText("Scan Directory"));
		await screen.findByText("Found 1 matched albums");
		fireEvent.click(screen.getByText("Import 1 Albums"));
		await screen.findByText("Import Complete!");
		expect(post).toHaveBeenLastCalledWith("/library-import/music/import", {
			directory_path: "/imports",
			albums: [{ deezer_album_id: 11, files: matchedAlbum.files }],
			root_folder_path: "/media/music",
			copy_mode: "move",
			media_profile_id: 3,
			monitored: false,
			artist_monitored: true,
		});
		expect(screen.getByText("1 files were skipped")).toBeTruthy();
		for (const key of ["artists", "albums", "tracks"]) {
			expect(invalidate).toHaveBeenCalledWith({ queryKey: [key] });
		}
	});

	test("a stopped import shows what it imported and says it stopped", async () => {
		answerJob(
			2,
			job(2, "music_import", "cancelled", {
				result: { ...importResult, cancelled: true },
			}),
		);
		await scanToReview();
		fireEvent.click(screen.getByText("Import 1 Albums"));
		await screen.findByText("Import Complete!");
		expect(screen.getByText(/The import was stopped/)).toBeTruthy();
	});

	test("a failed scan returns to the setup with the server's reason", async () => {
		post.mockRejectedValue({
			response: { data: { detail: "Directory not found: /imports" } },
		});
		renderModal();
		fireEvent.click(screen.getByText("Scan Directory"));
		await screen.findByText("Directory not found: /imports");
		expect(screen.getByText("Scan Directory")).toBeTruthy();
	});

	test("a failed scan job shows its error", async () => {
		answerJob(
			1,
			job(1, "music_scan", "failed", { error: "Deezer is unreachable" }),
		);
		renderModal();
		fireEvent.click(screen.getByText("Scan Directory"));
		await screen.findByText("Deezer is unreachable");
	});

	test("a refused import returns to the review with the server's reason", async () => {
		post.mockImplementation(async (url: string) => {
			if (url === "/library-import/music/scan")
				return { data: { job_id: 1 } };
			throw {
				response: {
					data: {
						detail: "Import job 5 is still importing files from /imports",
					},
				},
			};
		});
		await scanToReview();
		fireEvent.click(screen.getByText("Import 1 Albums"));
		await screen.findByText(
			"Import job 5 is still importing files from /imports",
		);
		await waitFor(() =>
			expect(screen.getByText("Import 1 Albums")).toBeTruthy(),
		);
	});

	test("an empty scan says no new audio files were found", async () => {
		answerJob(
			1,
			job(1, "music_scan", "completed", {
				result: { ...scanResult, albums: [], album_count: 0 },
			}),
		);
		renderModal();
		fireEvent.click(screen.getByText("Scan Directory"));
		await screen.findByText("No new audio files found");
	});
});

describe("video library import", () => {
	test("the import sends the chosen media profile", async () => {
		post.mockImplementation(async (url: string) => {
			if (url === "/library-import/scan")
				return {
					data: {
						matched_files: [
							{
								id: 7,
								title: "Film",
								scanned_file: {
									file_path: "/in/Film.mkv",
									file_name: "Film.mkv",
									title: "Film",
								},
							},
						],
						unmatched_files: [],
					},
				};
			return {
				data: {
					success_count: 1,
					failed_count: 0,
					imported_items: [],
					failed_items: [],
				},
			};
		});
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="movie" />,
		);
		expect(await screen.findByText("Import Movies Library")).toBeTruthy();
		fireEvent.change(
			screen.getByPlaceholderText("/path/to/existing/media"),
			{
				target: { value: "/in" },
			},
		);
		fireEvent.change(screen.getByPlaceholderText("/media/movies"), {
			target: { value: "/media/movies" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Media Profile" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "Portable" }),
		);
		fireEvent.click(screen.getByText("Scan Directory"));
		fireEvent.click(await screen.findByText("Import 1 Files"));
		await screen.findByText("Import Complete!");
		expect(post).toHaveBeenLastCalledWith(
			"/library-import/import",
			expect.objectContaining({ media_profile_id: 4 }),
		);
	});
});

describe("destination root folder", () => {
	const folders = [
		{
			id: 1,
			media_type: "music",
			name: "Old",
			root_path: "/old/music",
			priority: 1,
			is_active: true,
			is_default: false,
		},
		{
			id: 2,
			media_type: "music",
			name: "Main",
			root_path: "/kinora/media/music",
			priority: 2,
			is_active: true,
			is_default: true,
		},
	];

	beforeEach(() => {
		const fallback = get.getMockImplementation();
		get.mockImplementation(
			async (url: string, config?: Parameters<typeof api.get>[1]) => {
				if (url === "/root-folders") return { data: folders };
				return fallback!(url, config);
			},
		);
	});

	test("starts at the library's default root folder and stays empty once cleared", async () => {
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="music" />,
		);
		const destination = (await screen.findByDisplayValue(
			"/kinora/media/music",
		)) as HTMLInputElement;
		expect(get).toHaveBeenCalledWith("/root-folders", {
			params: { media_type: "music" },
		});

		fireEvent.change(destination, { target: { value: "" } });
		await waitFor(() => expect(destination.value).toBe(""));
	});
});
