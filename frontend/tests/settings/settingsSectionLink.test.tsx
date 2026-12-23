import { fireEvent, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, test, vi } from "vitest";
import SettingsPage from "@/app/settings/page";
import { renderWithClient } from "../renderWithClient";

// The address the settings page reads through useSearchParams, set per test.
const address = vi.hoisted(() => ({ search: new URLSearchParams() }));
const push = vi.hoisted(() => vi.fn());
// Permissions the signed in user lacks, set per test.
const lacking = vi.hoisted(() => new Set<string>());

vi.mock("next/navigation", () => ({
	useSearchParams: () => address.search,
	useRouter: () => ({ push, replace: vi.fn() }),
	usePathname: () => "/settings",
}));
vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(async () => ({ data: [] })),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: (permission: string) => !lacking.has(permission),
		canManage: () => true,
	}),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/components/settings/indexers/IndexersSection", () => ({
	default: () => <p>Indexers section</p>,
}));
vi.mock("@/components/settings/JellyfinSection", () => ({
	default: () => <p>Jellyfin section</p>,
}));
vi.mock("@/components/settings/mesh/MeshSection", () => ({
	default: () => <p>Mesh section</p>,
}));
vi.mock("@/components/settings/BlocklistSection", () => ({
	default: () => <p>Blocklist section</p>,
}));
vi.mock("@/components/settings/TrustedUploadersSection", () => ({
	default: () => <p>Trusted uploaders section</p>,
}));
vi.mock("@/components/settings/SystemStatusSection", () => ({
	default: () => <p>System status section</p>,
}));
vi.mock("@/components/settings/PlaybackSections", () => ({
	StreamingSection: () => <p>Streaming section</p>,
	ComputePoolSection: () => <p>Compute pool section</p>,
	MediaAnalysisSection: () => <p>Media analysis section</p>,
	ClipsSharingSection: () => <p>Clips and sharing section</p>,
	WatchPartiesSection: () => <p>Watch parties section</p>,
	TvAppSection: () => <p>TV app section</p>,
}));

const SECTION_MARKERS = [
	"Indexers section",
	"Jellyfin section",
	"Mesh section",
	"Blocklist section",
	"Trusted uploaders section",
	"System status section",
	"Streaming section",
	"Compute pool section",
	"Media analysis section",
	"Clips and sharing section",
	"Watch parties section",
	"TV app section",
];

function shownMarkers() {
	return SECTION_MARKERS.filter((marker) => screen.queryByText(marker));
}

beforeEach(() => {
	address.search = new URLSearchParams();
	push.mockClear();
	lacking.clear();
});

describe("settings section from the address", () => {
	test("opens the users section without a section in the address", async () => {
		renderWithClient(<SettingsPage />);
		expect(
			await screen.findByText(
				"Manage user accounts, roles, and permissions",
			),
		).toBeTruthy();
		expect(shownMarkers()).toEqual([]);
	});

	test.each([
		["indexers", "Indexers section"],
		["jellyfin", "Jellyfin section"],
		["mesh", "Mesh section"],
		["blocklist", "Blocklist section"],
		["trusted-uploaders", "Trusted uploaders section"],
		["streaming", "Streaming section"],
		["compute-pool", "Compute pool section"],
		["media-analysis", "Media analysis section"],
		["clips-sharing", "Clips and sharing section"],
		["watch-parties", "Watch parties section"],
		["tv-app", "TV app section"],
		["system-status", "System status section"],
	])("?section=%s opens that section", async (section, marker) => {
		address.search = new URLSearchParams({ section });
		renderWithClient(<SettingsPage />);
		expect(await screen.findByText(marker)).toBeTruthy();
		expect(shownMarkers()).toEqual([marker]);
		expect(
			screen.queryByText("Manage user accounts, roles, and permissions"),
		).toBeNull();
	});

	test("a section this account cannot see opens the first one", async () => {
		lacking.add("system.settings");
		address.search = new URLSearchParams({ section: "mesh" });
		renderWithClient(<SettingsPage />);
		expect(
			await screen.findByText(
				"Manage user accounts, roles, and permissions",
			),
		).toBeTruthy();
		expect(shownMarkers()).toEqual([]);
	});

	test("choosing a section puts it in the address", async () => {
		renderWithClient(<SettingsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "System Status" }),
		);
		expect(push).toHaveBeenCalledWith("/settings?section=system-status", {
			scroll: false,
		});
	});

	test("a new section in the address opens it, a repeat keeps the current one", async () => {
		address.search = new URLSearchParams({ section: "mesh" });
		const { rerender, queryClient } = renderWithClient(<SettingsPage />);
		const renderAgain = () =>
			rerender(
				<QueryClientProvider client={queryClient as QueryClient}>
					<SettingsPage />
				</QueryClientProvider>,
			);
		expect(await screen.findByText("Mesh section")).toBeTruthy();

		address.search = new URLSearchParams({ section: "indexers" });
		renderAgain();
		expect(await screen.findByText("Indexers section")).toBeTruthy();
		expect(shownMarkers()).toEqual(["Indexers section"]);

		// The same address again leaves the section alone.
		address.search = new URLSearchParams({ section: "indexers" });
		renderAgain();
		expect(shownMarkers()).toEqual(["Indexers section"]);

		address.search = new URLSearchParams({ section: "jellyfin" });
		renderAgain();
		expect(await screen.findByText("Jellyfin section")).toBeTruthy();
		expect(shownMarkers()).toEqual(["Jellyfin section"]);
	});
});

describe("settings sidebar groups", () => {
	test("the Playback group lists its sections", async () => {
		renderWithClient(<SettingsPage />);
		expect(await screen.findByText("Playback")).toBeTruthy();
		for (const name of [
			"Streaming",
			"Compute Pool",
			"Media Analysis",
			"Clips and Sharing",
			"Watch Parties",
			"TV App",
		])
			expect(screen.getByRole("button", { name })).toBeTruthy();
		expect(screen.getByText("Downloads & Indexers")).toBeTruthy();
		expect(screen.getByText("Integrations")).toBeTruthy();
	});
});
