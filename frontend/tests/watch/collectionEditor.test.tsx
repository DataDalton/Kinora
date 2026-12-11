import { useState } from "react";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import CollectionEditor from "@/components/watch/CollectionEditor";
import RuleBuilder from "@/components/watch/RuleBuilder";
import {
	WatchCollectionList,
	WatchCollectionView,
} from "@/components/watch/WatchCollections";
import {
	buildRules,
	draftFromCondition,
	newCondition,
	operatorOptions,
	seasonalDay,
	withField,
	type DraftCondition,
} from "@/components/watch/collectionRules";
import type { WatchCollection } from "@/lib/api/watch";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch/collections",
}));

vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: granted.has("system.admin"),
		canManage: (library: string) => granted.has(`${library}.manage`),
		canView: (library: string) => granted.has(`${library}.view`),
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const patch = vi.mocked(api.patch);
const del = vi.mocked(api.delete);

let activeProfile: Record<string, unknown> = {
	id: 1,
	name: "Sam",
	isKids: false,
};

function collection(overrides: Partial<WatchCollection>): WatchCollection {
	return {
		id: 1,
		name: "Collection",
		description: null,
		kind: "manual",
		itemCount: 0,
		pinned: false,
		posterPath: null,
		backdropPath: null,
		canEdit: true,
		isSystem: false,
		rules: null,
		seasonalStart: null,
		seasonalEnd: null,
		sort: null,
		...overrides,
	};
}

function card(id: number, title: string, mediaType = "movie") {
	return {
		mediaType,
		id,
		title,
		subtitle: null,
		year: 2001,
		posterPath: null,
		backdropPath: null,
		stillPath: null,
		progress: null,
		playable: true,
		badge: null,
	};
}

const listed = [
	collection({ id: 1, name: "Road Trips", canEdit: true }),
	collection({ id: 2, name: "Their Picks", canEdit: false }),
	collection({
		id: 3,
		name: "4K HDR",
		kind: "smart",
		isSystem: true,
		canEdit: false,
	}),
];

beforeEach(() => {
	granted.clear();
	activeProfile = { id: 1, name: "Sam", isKids: false };
	push.mockReset();
	get.mockReset();
	post.mockReset();
	patch.mockReset();
	del.mockReset();
	get.mockImplementation(async (url: string, config?: unknown) => {
		const params = (config as { params?: Record<string, unknown> })?.params;
		if (url === "/profiles/active") return { data: activeProfile };
		if (url === "/watch/collections")
			return {
				data: {
					collections: params?.all
						? [
								...listed,
								collection({
									id: 4,
									name: "Halloween",
									kind: "seasonal",
									isSystem: true,
									canEdit: false,
									seasonalStart: "10-01",
									seasonalEnd: "10-31",
								}),
							]
						: listed,
				},
			};
		if (url === "/movies/genres")
			return {
				data: {
					genres: [
						{ name: "Action", count: 4 },
						{ name: "Comedy", count: 2 },
					],
				},
			};
		if (url === "/shows/genres")
			return { data: { genres: [{ name: "Action", count: 3 }] } };
		if (url === "/watch/collections/suggestions")
			return { data: { values: [{ name: "christmas", count: 5 }] } };
		if (url === "/watch/search")
			return {
				data: {
					library: [
						card(21, "Night Train"),
						card(22, "Episode", "episode"),
					],
					requestable: [],
				},
			};
		if (url === "/watch/collections/1/items")
			return {
				data: {
					collection: listed[0],
					items: [card(11, "Kept Movie"), card(12, "Dropped Movie")],
					more: false,
				},
			};
		throw new Error(`unexpected GET ${url}`);
	});
	post.mockImplementation(async (url: string, body?: unknown) => {
		if (url === "/watch/collections/preview")
			return {
				data: {
					items: [card(31, "Matched Movie")],
					count: 7,
					more: true,
				},
			};
		if (url === "/watch/collections")
			return {
				data: collection({
					id: 40,
					...(body as Partial<WatchCollection>),
				}),
			};
		throw new Error(`unexpected POST ${url}`);
	});
	patch.mockImplementation(async (url: string, body?: unknown) => ({
		data: collection({ id: 1, ...(body as Partial<WatchCollection>) }),
	}));
	del.mockResolvedValue({ data: null });
});

async function choose(buttonLabel: string, optionName: string | RegExp) {
	fireEvent.click(await screen.findByRole("button", { name: buttonLabel }));
	fireEvent.click(await screen.findByRole("option", { name: optionName }));
}

describe("rule definitions", () => {
	test("each field offers only its own operators", () => {
		expect(operatorOptions("genre").map((option) => option.value)).toEqual([
			"includes",
			"excludes",
		]);
		expect(operatorOptions("year").map((option) => option.value)).toEqual([
			"is",
			"isNot",
			"gte",
			"lte",
			"between",
		]);
		expect(operatorOptions("hdr").map((option) => option.value)).toEqual([
			"is",
		]);
		expect(
			operatorOptions("addedWithinDays").map((option) => option.value),
		).toEqual(["within"]);
	});

	test("rules build only from complete conditions", () => {
		const genre = newCondition("genre");
		expect(buildRules("all", [genre])).toEqual({
			error: "Add at least one value to Genre.",
		});
		expect(buildRules("all", [])).toEqual({
			error: "Add at least one condition.",
		});
		const year: DraftCondition = {
			...newCondition("year"),
			op: "between",
			text: "1990",
			textEnd: "1980",
		};
		expect(buildRules("any", [year])).toEqual({
			error: "The first year of a range must not be after the last year.",
		});
		const built = buildRules("any", [
			{ ...genre, names: ["Action"] },
			{ ...year, textEnd: "1999" },
			{ ...newCondition("hdr"), text: "false" },
			{ ...newCondition("decade"), text: "1980" },
			{ ...newCondition("resolution"), text: "1080p", op: "gte" },
		]);
		expect(built).toEqual({
			rules: {
				match: "any",
				conditions: [
					{ field: "genre", op: "includes", value: ["Action"] },
					{ field: "year", op: "between", value: [1990, 1999] },
					{ field: "hdr", op: "is", value: false },
					{ field: "decade", op: "is", value: 1980 },
					{ field: "resolution", op: "gte", value: "1080p" },
				],
			},
		});
		expect(
			buildRules("all", [
				{ ...newCondition("addedWithinDays"), text: "0" },
			]),
		).toEqual({
			error: "Added needs a whole number from 1 to 3650.",
		});
	});

	test("stored conditions open as drafts and build back the same", () => {
		const stored = [
			{
				field: "keyword" as const,
				op: "excludes" as const,
				value: ["gore"],
			},
			{
				field: "year" as const,
				op: "between" as const,
				value: [1980, 1989],
			},
			{
				field: "mediaType" as const,
				op: "isNot" as const,
				value: ["album"],
			},
			{
				field: "certificationMaxAge" as const,
				op: "lte" as const,
				value: 12,
			},
			{
				field: "unwatchedInStartedSeries" as const,
				op: "is" as const,
				value: true,
			},
		];
		expect(buildRules("all", stored.map(draftFromCondition))).toEqual({
			rules: { match: "all", conditions: stored },
		});
	});

	test("a new field starts over with its first operator", () => {
		const changed = withField(
			{ ...newCondition("genre"), names: ["Action"], op: "excludes" },
			"year",
		);
		expect(changed.op).toBe("is");
		expect(changed.names).toEqual([]);
	});

	test("seasonal days clamp to the month", () => {
		expect(seasonalDay("02", "31")).toBe("02-29");
		expect(seasonalDay("04", "31")).toBe("04-30");
		expect(seasonalDay("12", "05")).toBe("12-05");
	});
});

describe("rule builder", () => {
	function renderBuilder(initial: DraftCondition[]) {
		let conditions = initial;
		function Harness() {
			const [state, setState] = useState(initial);
			return (
				<RuleBuilder
					match="all"
					conditions={state}
					onMatchChange={vi.fn()}
					onChange={(next) => {
						conditions = next;
						setState(next);
					}}
				/>
			);
		}
		renderWithClient(<Harness />);
		return { current: () => conditions };
	}

	test("genre suggestions come from the libraries the user views", async () => {
		granted.add("movies.view").add("shows.view");
		const { current } = renderBuilder([newCondition("genre")]);
		fireEvent.click(
			await screen.findByRole("button", { name: "Genre suggestions" }),
		);
		const action = await screen.findByRole("option", { name: /Action/ });
		expect(action.textContent).toContain("7 items");
		expect(get).not.toHaveBeenCalledWith("/anime/genres");
		fireEvent.click(action);
		expect(current()[0].names).toEqual(["Action"]);
		expect(
			screen.getByRole("button", { name: "Remove Action" }),
		).toBeTruthy();
	});

	test("typed names are added once and removed with their chip", async () => {
		const { current } = renderBuilder([newCondition("keyword")]);
		const input = screen.getByLabelText("Theme to add");
		fireEvent.change(input, { target: { value: "Heist" } });
		fireEvent.keyDown(input, { key: "Enter" });
		fireEvent.change(input, { target: { value: "heist" } });
		fireEvent.keyDown(input, { key: "Enter" });
		expect(current()[0].names).toEqual(["Heist"]);
		await screen.findByRole("button", { name: "Theme suggestions" });
		fireEvent.click(screen.getByRole("button", { name: "Remove Heist" }));
		expect(current()[0].names).toEqual([]);
	});

	test("changing the field limits the operators to that field", async () => {
		const { current } = renderBuilder([newCondition("genre")]);
		await choose("Field of condition 1", "Year");
		expect(current()[0].field).toBe("year");
		fireEvent.click(
			screen.getByRole("button", { name: "Operator of condition 1" }),
		);
		const options = (await screen.findAllByRole("option")).map(
			(option) => option.textContent,
		);
		expect(options).toEqual([
			"is",
			"is not",
			"is at least",
			"is at most",
			"is between",
		]);
		fireEvent.click(screen.getByRole("option", { name: "is between" }));
		expect(screen.getByLabelText("First year")).toBeTruthy();
		expect(screen.getByLabelText("Last year")).toBeTruthy();
	});

	test("conditions are added and removed", () => {
		const { current } = renderBuilder([newCondition("genre")]);
		fireEvent.click(screen.getByRole("button", { name: "Add condition" }));
		expect(current()).toHaveLength(2);
		fireEvent.click(
			screen.getByRole("button", { name: "Remove condition 1" }),
		);
		expect(current()).toHaveLength(1);
	});
});

describe("collection editor", () => {
	test("creates a smart collection with a live preview", async () => {
		granted.add("movies.view");
		const onClose = vi.fn();
		const onSaved = vi.fn();
		renderWithClient(
			<CollectionEditor
				collection={null}
				onClose={onClose}
				onSaved={onSaved}
			/>,
		);
		const dialog = screen.getByRole("dialog", { name: "New collection" });
		expect(dialog.getAttribute("aria-modal")).toBe("true");
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Action Night" },
		});
		await choose("Kind", /^Smart/);
		expect(
			screen.getByText("Add at least one value to Genre."),
		).toBeTruthy();
		await choose("Genre suggestions", /Action/);
		expect(await screen.findByText("7 items match")).toBeTruthy();
		expect(screen.getByText("Matched Movie")).toBeTruthy();
		expect(post).toHaveBeenCalledWith("/watch/collections/preview", {
			rules: {
				match: "all",
				conditions: [
					{ field: "genre", op: "includes", value: ["Action"] },
				],
			},
			sort: "added",
		});
		fireEvent.click(
			screen.getByRole("button", { name: "Create collection" }),
		);
		await waitFor(() => expect(onClose).toHaveBeenCalled());
		expect(post).toHaveBeenCalledWith("/watch/collections", {
			name: "Action Night",
			description: "",
			kind: "smart",
			sort: "added",
			rules: {
				match: "all",
				conditions: [
					{ field: "genre", op: "includes", value: ["Action"] },
				],
			},
		});
		expect(onSaved).toHaveBeenCalledWith(
			expect.objectContaining({ id: 40 }),
			true,
		);
	});

	test("a seasonal collection sends its window", async () => {
		renderWithClient(
			<CollectionEditor collection={null} onClose={vi.fn()} />,
		);
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Spooky" },
		});
		await choose("Kind", /^Seasonal/);
		await choose("Shown from month", "October");
		await choose("Shown until month", "October");
		await choose("Shown until day", "31");
		fireEvent.change(screen.getByLabelText("Genre to add"), {
			target: { value: "Horror" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Add genre" }));
		fireEvent.click(
			screen.getByRole("button", { name: "Create collection" }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/watch/collections",
				expect.objectContaining({
					kind: "seasonal",
					seasonalStart: "10-01",
					seasonalEnd: "10-31",
					sort: "rating",
				}),
			),
		);
	});

	test("a manual collection adds items from a library search", async () => {
		renderWithClient(
			<CollectionEditor collection={null} onClose={vi.fn()} />,
		);
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Trains" },
		});
		fireEvent.change(screen.getByLabelText("Add from the library"), {
			target: { value: "night" },
		});
		const results = await screen.findByRole("list", {
			name: "Search results",
		});
		expect(within(results).queryByText(/Episode/)).toBeNull();
		fireEvent.click(
			within(results).getByRole("button", { name: "Add Night Train" }),
		);
		expect(
			(
				within(results).getByRole("button", {
					name: "Add Night Train",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		fireEvent.click(
			screen.getByRole("button", { name: "Create collection" }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/watch/collections", {
				name: "Trains",
				description: "",
				kind: "manual",
				sort: "manual",
				items: [{ mediaType: "movie", id: 21 }],
			}),
		);
	});

	test("editing a manual collection removes items and saves the rest", async () => {
		renderWithClient(
			<CollectionEditor collection={listed[0]} onClose={vi.fn()} />,
		);
		const items = await screen.findByRole("list", {
			name: "Items in this collection",
		});
		fireEvent.click(
			within(items).getByRole("button", { name: "Remove Dropped Movie" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
		await waitFor(() =>
			expect(patch).toHaveBeenCalledWith("/watch/collections/1", {
				name: "Road Trips",
				description: "",
				kind: "manual",
				sort: "manual",
				items: [{ mediaType: "movie", id: 11 }],
			}),
		);
	});

	test("an edit that leaves the items alone does not send them", async () => {
		renderWithClient(
			<CollectionEditor collection={listed[0]} onClose={vi.fn()} />,
		);
		await screen.findByText("Kept Movie (2001)");
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Long Drives" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
		await waitFor(() => expect(patch).toHaveBeenCalled());
		expect(patch.mock.calls[0][1]).not.toHaveProperty("items");
	});

	test("a refused save shows the server's reason and Escape closes", async () => {
		post.mockRejectedValueOnce({
			response: { data: { detail: "A collection named Trains exists." } },
		});
		const onClose = vi.fn();
		renderWithClient(
			<CollectionEditor collection={null} onClose={onClose} />,
		);
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Trains" },
		});
		fireEvent.click(
			screen.getByRole("button", { name: "Create collection" }),
		);
		expect((await screen.findByRole("alert")).textContent).toContain(
			"A collection named Trains exists.",
		);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(onClose).toHaveBeenCalled();
	});

	test("a name is required", () => {
		renderWithClient(
			<CollectionEditor collection={null} onClose={vi.fn()} />,
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Create collection" }),
		);
		expect(screen.getByRole("alert").textContent).toContain(
			"A collection needs a name.",
		);
		expect(post).not.toHaveBeenCalled();
	});
});

describe("collection permissions", () => {
	test("only collections the user can edit offer edit and delete", async () => {
		granted.add("movies.manage");
		renderWithClient(<WatchCollectionList />);
		await screen.findByText("Road Trips");
		expect(
			screen.getByRole("button", { name: "Edit Road Trips" }),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Delete Road Trips" }),
		).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: "Edit Their Picks" }),
		).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Edit 4K HDR" }),
		).toBeNull();
		expect(screen.getByText("Kept up to date by Kinora")).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "New collection" }),
		).toBeTruthy();
	});

	test("users without a manage permission cannot create", async () => {
		granted.add("movies.view");
		renderWithClient(<WatchCollectionList />);
		await screen.findByText("Road Trips");
		expect(
			screen.queryByRole("button", { name: "New collection" }),
		).toBeNull();
	});

	test("kids profiles neither create nor edit", async () => {
		granted.add("system.admin");
		activeProfile = { id: 3, name: "Kit", isKids: true };
		renderWithClient(<WatchCollectionList />);
		await screen.findByText("Road Trips");
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/profiles/active"),
		);
		await waitFor(() =>
			expect(
				screen.queryByRole("button", { name: "New collection" }),
			).toBeNull(),
		);
		expect(
			screen.queryByRole("button", { name: "Edit Road Trips" }),
		).toBeNull();
	});

	test("the toggle lists seasonal collections out of season", async () => {
		renderWithClient(<WatchCollectionList />);
		await screen.findByText("Road Trips");
		expect(screen.queryByText("Halloween")).toBeNull();
		fireEvent.click(
			screen.getByRole("switch", {
				name: "Show seasonal collections out of season",
			}),
		);
		expect(await screen.findByText("Halloween")).toBeTruthy();
		expect(screen.getByText("October 1 to October 31")).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/watch/collections", {
			params: { all: true },
		});
	});

	test("deleting from the collection page confirms and returns to the list", async () => {
		granted.add("system.admin");
		renderWithClient(<WatchCollectionView id={1} />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Delete Road Trips" }),
		);
		const confirm = await screen.findByRole("dialog", {
			name: "Delete collection",
		});
		fireEvent.click(
			within(confirm).getByRole("button", { name: "Delete" }),
		);
		await waitFor(() =>
			expect(del).toHaveBeenCalledWith("/watch/collections/1"),
		);
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/watch/collections"),
		);
	});

	test("the edit button opens the editor dialog", async () => {
		renderWithClient(<WatchCollectionView id={1} />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Edit Road Trips" }),
		);
		expect(
			await screen.findByRole("dialog", { name: "Edit Road Trips" }),
		).toBeTruthy();
		expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
			"Road Trips",
		);
	});
});
