import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshServeLimits from "@/components/settings/mesh/MeshServeLimits";
import MeshSharingChoices from "@/components/settings/mesh/MeshSharingChoices";
import {
	boundedStops,
	switchColumn,
} from "@/components/settings/mesh/meshUtils";
import {
	newDraft,
	toWrite,
} from "@/components/settings/indexers/IndexerEditor";
import { MESH_MALWARE_CODE, isMeshMalwareRefusal } from "@/lib/meshMalware";
import { genreColor } from "@/app/discover/genres";
import type { IndexerOptions } from "@/types/indexer";
import { renderWithClient } from "../renderWithClient";
import { makeGlobalState } from "./meshFixtures";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const get = vi.mocked(api.get);

beforeEach(() => {
	get.mockReset();
});

describe("slider stops follow the bounds the backend sends", () => {
	test("boundedStops starts at min, ends at max and keeps the ladder between", () => {
		expect(boundedStops([2, 5, 10, 200], { min: 5, max: 100 })).toEqual([
			5,
			10,
			100,
			null,
		]);
	});

	test("the upload slider starts at the served minimum", () => {
		const state = makeGlobalState({ upload: 512 });
		state.serve_caps.global_serve_upload_kib.min = 64;
		state.serve_caps.global_serve_upload_kib.max = 2048;
		renderWithClient(<MeshServeLimits state={state} />);
		const upload = screen.getByRole("slider", {
			name: "Upload per torrent",
		}) as HTMLInputElement;
		fireEvent.change(upload, { target: { value: "0" } });
		expect(upload.getAttribute("aria-valuetext")).toBe("64 KB/s");
		fireEvent.change(upload, { target: { value: upload.max } });
		expect(upload.getAttribute("aria-valuetext")).toBe("Unlimited");
		fireEvent.change(upload, {
			target: { value: String(Number(upload.max) - 1) },
		});
		expect(upload.getAttribute("aria-valuetext")).toBe("2 MB/s");
	});

	test("the connection sliders start at the served minimum", () => {
		const state = makeGlobalState({ peers: 4 });
		state.serve_caps.global_serve_max_peers.min = 2;
		renderWithClient(<MeshServeLimits state={state} />);
		const peers = screen.getByRole("slider", {
			name: "Strangers per torrent",
		}) as HTMLInputElement;
		fireEvent.change(peers, { target: { value: "0" } });
		expect(peers.getAttribute("aria-valuetext")).toBe("2");
	});
});

describe("switch columns come from the backend's switch list", () => {
	const switches = [
		{
			kind: "release.bundle",
			label: "Release facts",
			share: "share_releases",
			use: "use_releases",
		},
		{ kind: "hints", label: "Hints", share: null, use: "use_hints" },
	];

	test("each side reads its column", () => {
		expect(switchColumn(switches, "release.bundle", "share")).toBe(
			"share_releases",
		);
		expect(switchColumn(switches, "hints", "share")).toBeNull();
		expect(switchColumn(switches, "missing", "use")).toBeNull();
	});
});

describe("per-mesh sharing choices use the served labels", () => {
	test("labels and use wording come from each entry", async () => {
		get.mockResolvedValue({
			data: {
				kinds: [
					{
						kind: "malware",
						label: "Served malware label",
						use_only: false,
						global: true,
						override: null,
						effective: true,
					},
					{
						kind: "peers",
						label: "Served peers label",
						use_only: true,
						global: false,
						override: null,
						effective: false,
					},
				],
				indexers: [],
			},
		});
		renderWithClient(<MeshSharingChoices meshId={1} />);
		expect(await screen.findByText("Served malware label")).toBeTruthy();
		expect(screen.getByText("Served peers label")).toBeTruthy();
		expect(screen.getByText("Share")).toBeTruthy();
		expect(screen.getByText("Use")).toBeTruthy();
	});
});

describe("mesh malware refusal", () => {
	test("is recognized by its code", () => {
		expect(
			isMeshMalwareRefusal({
				response: {
					status: 409,
					data: { detail: { code: MESH_MALWARE_CODE, message: "x" } },
				},
			}),
		).toBe(true);
		expect(
			isMeshMalwareRefusal({
				response: {
					status: 409,
					data: {
						detail: "Mesh members reported this torrent as malware",
					},
				},
			}),
		).toBe(false);
		expect(
			isMeshMalwareRefusal({
				response: {
					status: 400,
					data: { detail: { code: MESH_MALWARE_CODE } },
				},
			}),
		).toBe(false);
	});
});

describe("indexer editor values come from the options endpoint", () => {
	const options: IndexerOptions = {
		scopes: [
			{ id: "movies", name: "Movies" },
			{ id: "books", name: "Books" },
		],
		trust_tiers: [{ id: "custom", name: "Custom", description: "" }],
		defaults: { trust_tier: "custom", min_interval_seconds: 7 },
		max_min_interval_seconds: 3600,
	};

	test("a new indexer starts with the served defaults and scopes", () => {
		const draft = newDraft(options, "torznab");
		expect(draft.trustTier).toBe("custom");
		expect(draft.minIntervalSeconds).toBe("7");
		expect(Object.keys(draft.categories)).toEqual(["movies", "books"]);
	});

	test("an emptied interval sends null so the backend uses its default", () => {
		const draft = {
			...newDraft(options, "torznab"),
			minIntervalSeconds: "",
		};
		expect(toWrite(draft, options).min_interval_seconds).toBeNull();
		expect(
			toWrite({ ...draft, minIntervalSeconds: "0" }, options)
				.min_interval_seconds,
		).toBe(0);
	});
});

describe("discover genre colors", () => {
	test("follow the served order and fall back to gray for unknown genres", () => {
		expect(genreColor(0)).toBe("from-red-500 to-orange-600");
		expect(genreColor(-1)).toBe("from-gray-500 to-gray-700");
	});
});
