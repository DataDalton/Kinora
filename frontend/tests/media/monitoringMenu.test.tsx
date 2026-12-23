import type { ComponentProps } from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MonitoringOptionsDropdown from "@/components/MonitoringOptionsDropdown";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ canManage: () => true }),
}));

const get = vi.mocked(api.get);
const put = vi.mocked(api.put);

type Props = ComponentProps<typeof MonitoringOptionsDropdown>;

function openMenu(props: Partial<Props>) {
	renderWithClient(
		<MonitoringOptionsDropdown
			mediaType="show"
			mediaId={7}
			section="monitoring"
			currentState={{ monitored: false, upgradeAllowed: null }}
			{...props}
		/>,
	);
	fireEvent.click(screen.getByRole("button"));
}

const optionNames = () =>
	screen
		.getAllByRole("menuitemradio")
		.map((option) => option.querySelector("p")?.textContent);
const pick = (name: RegExp) =>
	fireEvent.click(screen.getByRole("menuitemradio", { name }));

beforeEach(() => {
	vi.clearAllMocks();
	put.mockResolvedValue({ data: {} });
	get.mockResolvedValue({ data: { missing: 0 } });
});

test.each([
	["a show", { mediaType: "show" }],
	["an anime", { mediaType: "anime" }],
	["a movie series", { mediaType: "movie", movieSeries: true }],
] as [string, Partial<Props>][])("%s has one list of choices", (_, props) => {
	openMenu(props);
	expect(optionNames()).toEqual([
		"Not monitored",
		"Everything",
		"New releases only",
		"Already released only",
	]);
});

test("a single movie is monitored or not", async () => {
	openMenu({ mediaType: "movie" });
	expect(optionNames()).toEqual(["Not monitored", "Monitored"]);
	pick(/^Monitored/);
	await waitFor(() =>
		expect(put).toHaveBeenCalledWith("/movies/7/monitoring", {
			monitored: true,
		}),
	);
	expect(get).not.toHaveBeenCalled();
});

test.each([
	[{ mediaType: "show" }, "/shows/7/monitoring", "seasonMonitoring"],
	[{ mediaType: "anime" }, "/anime/7/monitoring", "episodeMonitoring"],
	[
		{ mediaType: "movie", movieSeries: true },
		"/movies/series/7/monitoring",
		"seasonMonitoring",
	],
] as [Partial<Props>, string, string][])(
	"a choice turns monitoring on in the same save",
	async (props, endpoint, field) => {
		openMenu(props);
		pick(/New releases only/);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(endpoint, {
				monitored: true,
				[field]: "future",
			}),
		);
	},
);

test("missing episodes are asked about before anything is saved", async () => {
	get.mockResolvedValue({ data: { missing: 5 } });
	openMenu({});
	pick(/Everything/);
	expect(
		await screen.findByText("Download 5 missing episodes?"),
	).toBeTruthy();
	expect(get).toHaveBeenCalledWith("/shows/7/monitoring/missing", {
		params: { choice: "all" },
	});
	expect(put).not.toHaveBeenCalled();

	fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
	expect(screen.queryByText("Download 5 missing episodes?")).toBeNull();
	expect(put).not.toHaveBeenCalled();

	fireEvent.click(screen.getByRole("button"));
	pick(/Everything/);
	fireEvent.click(await screen.findByRole("button", { name: "Download" }));
	await waitFor(() =>
		expect(put).toHaveBeenCalledWith("/shows/7/monitoring", {
			monitored: true,
			seasonMonitoring: "all",
		}),
	);
});

test.each([
	[{ monitored: false, seriesChoice: "future" }, "Not monitored"],
	[{ monitored: true, seriesChoice: "none" }, "Not monitored"],
	[{ monitored: true, seriesChoice: "future" }, "New releases only"],
	[{ monitored: true }, "Everything"],
] as [Partial<Props["currentState"]>, string][])(
	"the button names the choice in effect",
	(state, label) => {
		renderWithClient(
			<MonitoringOptionsDropdown
				mediaType="show"
				mediaId={7}
				section="monitoring"
				currentState={{
					monitored: false,
					upgradeAllowed: null,
					...state,
				}}
			/>,
		);
		expect(screen.getByRole("button").textContent).toBe(label);
	},
);

test("quality upgrades are saved on their own", async () => {
	openMenu({ section: "upgrades" });
	expect(optionNames()).toEqual(["Profile Default", "Allowed", "Disabled"]);
	pick(/Allowed/);
	await waitFor(() =>
		expect(put).toHaveBeenCalledWith("/shows/7/monitoring", {
			upgradeAllowed: true,
		}),
	);
});
