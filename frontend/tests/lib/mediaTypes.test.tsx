import { screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import {
	type MediaTypeCatalog,
	downloadCategories,
	mediaItemPath,
	mediaTypeOf,
	scopeLabel,
	useMediaTypes,
} from "@/lib/mediaTypes";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn() } }));

// Values no frontend list holds, so anything shown came from the API.
const CATALOG: MediaTypeCatalog = {
	media_types: [
		{
			key: "movie",
			label: "Film-From-Api",
			plural_label: "Films-From-Api",
			scope: "movies",
			scope_label: "Library-From-Api",
			path: "/films-from-api/{id}",
			api_path: "/movies",
			download_as: "movie",
			category: "films-category",
			has_folder: true,
		},
		{
			key: "collection",
			label: "Collection",
			plural_label: "Collections",
			scope: "movies",
			scope_label: "Library-From-Api",
			path: "/collections/{id}",
			api_path: "/collections",
			download_as: null,
			category: null,
			has_folder: false,
		},
		{
			key: "extra",
			label: "Extra",
			plural_label: "Extras",
			scope: "movies",
			scope_label: "Library-From-Api",
			path: "/extras/{id}",
			api_path: "/extras",
			download_as: "movie",
			category: "films-category",
			has_folder: false,
		},
	],
	scopes: [
		{
			id: "movies",
			label: "Library-From-Api",
			path: "/movies",
			search_type: "movie",
		},
	],
};

describe("downloadCategories", () => {
	test("lists each served category once, named by its library", () => {
		expect(downloadCategories(CATALOG)).toEqual([
			{ value: "films-category", label: "Library-From-Api" },
		]);
		expect(downloadCategories(undefined)).toEqual([]);
	});
});

describe("media type lookups", () => {
	test("read labels and paths from the served catalog", () => {
		expect(mediaTypeOf(CATALOG, "movie")?.label).toBe("Film-From-Api");
		expect(mediaItemPath(CATALOG, "movie", 7)).toBe("/films-from-api/7");
		expect(scopeLabel(CATALOG, "movies")).toBe("Library-From-Api");
	});

	test("return nothing for an unknown type or before the catalog loads", () => {
		expect(mediaTypeOf(CATALOG, "unknown")).toBeNull();
		expect(mediaItemPath(undefined, "movie", 7)).toBeNull();
		expect(mediaItemPath(CATALOG, "movie", null)).toBeNull();
	});

	test("the hook loads the catalog from the API", async () => {
		vi.mocked(api.get).mockResolvedValue({ data: CATALOG });
		function Probe() {
			const { data } = useMediaTypes();
			return <div>{data ? scopeLabel(data, "movies") : "loading"}</div>;
		}
		renderWithClient(<Probe />);
		await waitFor(() =>
			expect(screen.getByText("Library-From-Api")).toBeTruthy(),
		);
		expect(api.get).toHaveBeenCalledWith("/media-types/");
	});
});
