import { screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	PermissionProvider,
	mediaPermission,
	usePermissions,
} from "@/contexts/PermissionContext";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn() };
	return { default: client, api: client };
});

// The map /auth/me serves, with one entry the frontend never names so a pass proves the map is read.
const PREFIXES = {
	movie: "movies",
	movies: "movies",
	show: "shows",
	track: "music",
	"type-from-api": "anime",
};

function Probe() {
	const {
		loading,
		canApprove,
		canView,
		canManage,
		canApproveRequests,
		canRequestMedia,
	} = usePermissions();
	if (loading) return <p>loading</p>;
	return (
		<ul>
			<li>approve movie {String(canApprove("movie"))}</li>
			<li>approve show {String(canApprove("show"))}</li>
			<li>view movies {String(canView("movies"))}</li>
			<li>manage track {String(canManage("track"))}</li>
			<li>view api type {String(canView("type-from-api"))}</li>
			<li>view unknown {String(canView("unknown"))}</li>
			<li>approve requests {String(canApproveRequests)}</li>
			<li>request media {String(canRequestMedia)}</li>
		</ul>
	);
}

describe("PermissionContext media helpers", () => {
	beforeEach(() => {
		document.cookie = "access_token=test; path=/";
	});
	afterEach(() => {
		document.cookie = "access_token=; max-age=0; path=/";
	});

	test("singular request media types resolve through the served map", async () => {
		vi.mocked(api.get).mockResolvedValue({
			data: {
				id: 1,
				username: "approver",
				groups: [],
				permissions: [
					"movies.approve",
					"movies.view",
					"music.manage",
					"anime.view",
				],
				canApproveRequests: true,
				canRequestMedia: false,
				mediaPermissionPrefixes: PREFIXES,
			},
		});
		renderWithClient(
			<PermissionProvider>
				<Probe />
			</PermissionProvider>,
		);
		await waitFor(() =>
			expect(screen.getByText("approve movie true")).toBeTruthy(),
		);
		expect(screen.getByText("approve show false")).toBeTruthy();
		expect(screen.getByText("view movies true")).toBeTruthy();
		expect(screen.getByText("manage track true")).toBeTruthy();
		expect(screen.getByText("view api type true")).toBeTruthy();
		expect(screen.getByText("view unknown false")).toBeTruthy();
		expect(screen.getByText("approve requests true")).toBeTruthy();
		expect(screen.getByText("request media false")).toBeTruthy();
		expect(api.get).toHaveBeenCalledWith("/auth/me");
	});

	test("an unknown media type needs system.admin, the same as the backend", () => {
		expect(mediaPermission(PREFIXES, "movie", "approve")).toBe(
			"movies.approve",
		);
		expect(mediaPermission(PREFIXES, "Track", "download")).toBe(
			"music.download",
		);
		expect(mediaPermission(PREFIXES, "podcast", "view")).toBe(
			"system.admin",
		);
	});
});
