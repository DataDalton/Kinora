import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshSection from "@/components/settings/mesh/MeshSection";
import { renderWithClient } from "../renderWithClient";
import { makeOverview } from "./meshFixtures";

const navigation = vi.hoisted(() => ({
	push: vi.fn(),
	params: new URLSearchParams(),
}));
const permissions = vi.hoisted(() => ({ granted: ["system.settings"] }));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: navigation.push }),
	useSearchParams: () => navigation.params,
}));
vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (name: string) => permissions.granted.includes(name),
	}),
}));
vi.mock("@/components/PageHeader", () => ({
	default: ({ title }: { title: string }) => <h1>{title}</h1>,
}));

// Every card is replaced by a marker naming it, so the test sees which cards a tab shows
// without each card's own queries.
vi.mock("@/components/settings/mesh/MeshNodeCard", () => ({
	default: () => <div data-card="MeshNodeCard" />,
}));
vi.mock("@/components/settings/mesh/MeshHealthCard", () => ({
	default: () => <div data-card="MeshHealthCard" />,
}));
vi.mock("@/components/settings/mesh/MeshServingCard", () => ({
	default: () => <div data-card="MeshServingCard" />,
}));
vi.mock("@/components/settings/mesh/MeshNameCard", () => ({
	default: () => <div data-card="MeshNameCard" />,
}));
vi.mock("@/components/settings/mesh/MeshListCard", () => ({
	default: () => <div data-card="MeshListCard" />,
}));
vi.mock("@/components/settings/mesh/MeshGlobalCard", () => ({
	default: () => <div data-card="MeshGlobalCard" />,
}));
vi.mock("@/components/settings/mesh/MeshDownloadsCard", () => ({
	default: () => <div data-card="MeshDownloadsCard" />,
}));
vi.mock("@/components/settings/mesh/MeshSeedHelpCard", () => ({
	default: () => <div data-card="MeshSeedHelpCard" />,
}));
vi.mock("@/components/settings/mesh/MeshSharingCard", () => ({
	default: () => <div data-card="MeshSharingCard" />,
}));
vi.mock("@/components/settings/mesh/MeshPreviewCard", () => ({
	default: () => <div data-card="MeshPreviewCard" />,
}));
vi.mock("@/components/settings/mesh/MeshWorkCard", () => ({
	default: () => <div data-card="MeshWorkCard" />,
}));
vi.mock("@/components/settings/mesh/MeshSuggestionsCard", () => ({
	default: () => <div data-card="MeshSuggestionsCard" />,
}));
vi.mock("@/components/settings/mesh/MeshIdentityCard", () => ({
	default: () => <div data-card="MeshIdentityCard" />,
}));
vi.mock("@/components/settings/mesh/MeshBackupCard", () => ({
	default: () => <div data-card="MeshBackupCard" />,
}));
vi.mock("@/components/settings/mesh/MeshActivityCard", () => ({
	default: () => <div data-card="MeshActivityCard" />,
}));

const get = vi.mocked(api.get);

beforeEach(() => {
	navigation.push.mockReset();
	navigation.params = new URLSearchParams();
	permissions.granted = ["system.settings"];
	get.mockReset();
	get.mockResolvedValue({ data: makeOverview() });
});

function shownCards() {
	return Array.from(document.querySelectorAll("[data-card]")).map((card) =>
		card.getAttribute("data-card"),
	);
}

const TAB_CARDS: [string, string, string[]][] = [
	[
		"overview",
		"Overview",
		["MeshNodeCard", "MeshHealthCard", "MeshServingCard"],
	],
	["meshes", "Private", ["MeshNameCard", "MeshListCard"]],
	["global", "Global", ["MeshGlobalCard"]],
	["downloads", "Downloads", ["MeshDownloadsCard", "MeshSeedHelpCard"]],
	["sharing", "Sharing", ["MeshSharingCard", "MeshPreviewCard"]],
	["work", "Shared work", ["MeshWorkCard"]],
	["suggestions", "Suggestions", ["MeshSuggestionsCard"]],
	["key", "Key and backup", ["MeshIdentityCard", "MeshBackupCard"]],
	["activity", "Activity", ["MeshActivityCard"]],
];

describe("MeshSection tabs", () => {
	test("lists every tab in order and opens Overview without a tab in the URL", async () => {
		renderWithClient(<MeshSection />);
		const tabs = screen.getAllByRole("tab");
		expect(tabs.map((tab) => tab.textContent)).toEqual(
			TAB_CARDS.map(([, label]) => label),
		);
		expect(
			screen
				.getByRole("tab", { name: "Overview" })
				.getAttribute("aria-selected"),
		).toBe("true");
		await waitFor(() => expect(shownCards()).toEqual(TAB_CARDS[0][2]));
		expect(get).toHaveBeenCalledWith("/mesh");
	});

	test.each(TAB_CARDS)(
		"the tab=%s URL selects %s and shows its cards",
		async (id, label, cards) => {
			navigation.params = new URLSearchParams(`section=mesh&tab=${id}`);
			renderWithClient(<MeshSection />);
			expect(
				screen
					.getByRole("tab", { name: label })
					.getAttribute("aria-selected"),
			).toBe("true");
			expect(
				screen
					.getAllByRole("tab")
					.filter(
						(tab) => tab.getAttribute("aria-selected") === "true",
					),
			).toHaveLength(1);
			await waitFor(() => expect(shownCards()).toEqual(cards));
		},
	);

	test("an unknown tab in the URL falls back to Overview", () => {
		navigation.params = new URLSearchParams("section=mesh&tab=nothing");
		renderWithClient(<MeshSection />);
		expect(
			screen
				.getByRole("tab", { name: "Overview" })
				.getAttribute("aria-selected"),
		).toBe("true");
	});

	test("clicking a tab pushes its URL without scrolling", () => {
		renderWithClient(<MeshSection />);
		fireEvent.click(screen.getByRole("tab", { name: "Key and backup" }));
		expect(navigation.push).toHaveBeenCalledWith(
			"/settings?section=mesh&tab=key",
			{ scroll: false },
		);
	});

	test("the state notice links open their tab through the URL", async () => {
		get.mockResolvedValue({
			data: makeOverview({ enabled: false, paused: false }),
		});
		renderWithClient(<MeshSection />);
		const link = await screen.findByRole("button", {
			name: "Private meshes",
		});
		fireEvent.click(link);
		expect(navigation.push).toHaveBeenCalledWith(
			"/settings?section=mesh&tab=meshes",
			{ scroll: false },
		);
	});

	test("shows the loading line until the overview arrives", () => {
		get.mockReturnValue(new Promise(() => {}));
		renderWithClient(<MeshSection />);
		expect(screen.getByText("Loading mesh settings...")).toBeTruthy();
		expect(shownCards()).toEqual([]);
	});

	test("shows the server's reason when the overview fails", async () => {
		get.mockRejectedValue({ response: { data: { detail: "Mesh down" } } });
		renderWithClient(<MeshSection />);
		expect(await screen.findByText("Mesh down")).toBeTruthy();
	});

	test("renders nothing and asks nothing without the settings permission", () => {
		permissions.granted = [];
		const { container } = renderWithClient(<MeshSection />);
		expect(container.textContent).toBe("");
		expect(get).not.toHaveBeenCalled();
	});
});
