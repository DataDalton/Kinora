import { NextRequest } from "next/server";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import TvAppDetails from "@/components/tvApp/TvAppDetails";
import WatchTopBar from "@/components/watch/WatchTopBar";
import { GET as shortLinkRoute } from "@/app/tv/route";
import { proxy } from "@/proxy";
import {
	shortDownloadLink,
	TV_APP_REPOSITORY_SETTING,
	type AndroidRelease,
} from "@/lib/api/tvApp";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => {
	const permissions = {
		hasPermission: (permission: string) => granted.has(permission),
	};
	return {
		usePermissions: () => permissions,
		useOptionalPermissions: () => permissions,
	};
});
const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));

const get = vi.mocked(api.get);
const put = vi.mocked(api.put);

const SHA = "d".repeat(64);

function release(overrides: Partial<AndroidRelease> = {}): AndroidRelease {
	return {
		repository: "DataDalton/Kinora",
		releasesUrl: "https://github.com/DataDalton/Kinora/releases",
		available: true,
		version: "1.2.0",
		tagName: "v1.2.0",
		name: "1.2.0",
		publishedAt: "2026-11-30T10:00:00Z",
		releaseUrl: "https://github.com/DataDalton/Kinora/releases/tag/v1.2.0",
		fileName: "kinora-tv-1.2.0.apk",
		downloadUrl:
			"https://github.com/DataDalton/Kinora/releases/download/v1.2.0/kinora-tv-1.2.0.apk",
		size: 20 * 1024 * 1024,
		sha256: SHA,
		notes: "Remote control from a phone.",
		qrCode: "data:image/png;base64,AAAA",
		shortPath: "/tv",
		checkedAt: "2026-12-01T00:00:00Z",
		...overrides,
	};
}

function answer(
	body: AndroidRelease | Error,
	repository = "DataDalton/Kinora",
) {
	get.mockImplementation(async (url: string) => {
		if (url === "/apps/android") {
			if (body instanceof Error) throw body;
			return { data: body };
		}
		if (url === `/settings/${TV_APP_REPOSITORY_SETTING}`)
			return { data: { value: repository } };
		throw new Error(`unexpected ${url}`);
	});
}

beforeEach(() => {
	get.mockReset();
	put.mockReset();
	push.mockReset();
	granted.clear();
});

describe("TV app page", () => {
	test("shows the newest release with its QR code, short link and steps", async () => {
		answer(release());
		renderWithClient(<TvAppDetails />);

		expect(await screen.findByText("1.2.0")).toBeTruthy();
		const qr = screen.getByAltText(
			"QR code that downloads the TV app APK",
		) as HTMLImageElement;
		expect(qr.src).toBe("data:image/png;base64,AAAA");
		const shortLink = `${window.location.origin}/tv`;
		expect(screen.getAllByText(shortLink).length).toBe(2);
		expect(screen.getByText(SHA)).toBeTruthy();
		expect(screen.getByText(/20 MB/)).toBeTruthy();
		expect(screen.getByText("Remote control from a phone.")).toBeTruthy();
		expect(screen.getByText("Install with Downloader")).toBeTruthy();
		expect(screen.getByText(/Install unknown apps/)).toBeTruthy();
		expect(screen.getByText(/Unknown\s+sources/)).toBeTruthy();
		expect(
			screen.getByText("Google Play and Amazon Appstore"),
		).toBeTruthy();
		const download = screen.getByText(/Download kinora-tv-1\.2\.0\.apk/);
		expect(download.closest("a")?.getAttribute("href")).toBe(
			release().downloadUrl,
		);
	});

	test("shows the empty state before the first release", async () => {
		answer(
			release({
				available: false,
				version: null,
				downloadUrl: null,
				qrCode: null,
				sha256: null,
			}),
		);
		renderWithClient(<TvAppDetails />);

		expect(await screen.findByText("No TV app release yet")).toBeTruthy();
		expect(
			screen.getByText(/once the first release is published/),
		).toBeTruthy();
		expect(screen.queryByText("Install with Downloader")).toBeNull();
		expect(
			screen.getByText("Google Play and Amazon Appstore"),
		).toBeTruthy();
	});

	test("shows the server's error and tries again", async () => {
		answer(
			Object.assign(new Error("bad gateway"), {
				response: { data: { detail: "GitHub could not be reached." } },
			}),
		);
		renderWithClient(<TvAppDetails />);

		expect(
			await screen.findByText("GitHub could not be reached."),
		).toBeTruthy();
		answer(release());
		fireEvent.click(screen.getByText("Try again"));
		expect(await screen.findByText("1.2.0")).toBeTruthy();
	});

	test("hides the release source from other users", async () => {
		answer(release());
		renderWithClient(<TvAppDetails />);
		await screen.findByText("1.2.0");
		expect(screen.queryByText("Release source")).toBeNull();
	});

	test("lets an administrator change the release source", async () => {
		granted.add("system.admin");
		answer(release());
		put.mockResolvedValue({ data: {} });
		renderWithClient(<TvAppDetails />);

		const field = (await screen.findByLabelText(
			"GitHub repository",
		)) as HTMLInputElement;
		expect(field.value).toBe("DataDalton/Kinora");
		fireEvent.change(field, { target: { value: " Someone/Fork " } });
		fireEvent.click(screen.getByText("Save"));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				`/settings/${TV_APP_REPOSITORY_SETTING}`,
				{ value: "Someone/Fork" },
			),
		);
	});
});

describe("TV app links", () => {
	test("builds the short link on the page origin", () => {
		expect(shortDownloadLink("http://192.168.1.5/", "/tv")).toBe(
			"http://192.168.1.5/tv",
		);
	});

	test("the short link redirects to the download endpoint", () => {
		const response = shortLinkRoute();
		expect(response.status).toBe(302);
		expect(response.headers.get("location")).toMatch(
			/\/api\/v1\/apps\/android\/download$/,
		);
	});

	test("the short link opens without a session", () => {
		const response = proxy(
			new NextRequest(new URL("/tv", "http://kinora.test")),
		);
		expect(response.headers.get("location")).toBeNull();
	});

	test("the Watch layout lays the install steps out as numbered cards", async () => {
		answer(release());
		renderWithClient(<TvAppDetails layout="watch" />);
		expect(await screen.findByText("1.2.0")).toBeTruthy();
		const steps = screen.getByRole("region", {
			name: "Install with Downloader",
		});
		expect(steps.querySelectorAll("li > p").length).toBe(5);
		expect(screen.getByText("Remote control from a phone.")).toBeTruthy();
		expect(screen.getByText(/Install unknown apps/)).toBeTruthy();
	});

	test("the Watch top bar has a search field and labelled discovery links", () => {
		renderWithClient(
			<WatchTopBar pathname="/watch/quotes" profile={null} />,
		);
		expect(
			screen.getByRole("link", { name: "Search" }).getAttribute("href"),
		).toBe("/watch/search");
		const quotes = screen.getByRole("link", { name: "Find a line" });
		expect(quotes.getAttribute("aria-current")).toBe("page");
		expect(quotes.getAttribute("title")).toBe("Find a line");
		expect(quotes.textContent).toBe("Find a line");
		expect(
			screen
				.getByRole("link", { name: "Pick something" })
				.getAttribute("href"),
		).toBe("/watch/picker");
		expect(
			screen.getByRole("link", { name: "Up Later" }).getAttribute("href"),
		).toBe("/watch/later");
		const links = screen
			.getAllByRole("link")
			.map((link) => link.getAttribute("aria-label"));
		expect(links.indexOf("Collections")).toBeLessThan(
			links.indexOf("Search"),
		);
	});

	test("the Watch mode profile menu opens the TV app page", () => {
		renderWithClient(<WatchTopBar pathname="/watch" profile={null} />);
		fireEvent.click(screen.getByLabelText("Profile"));
		fireEvent.click(screen.getByText("TV app"));
		expect(push).toHaveBeenCalledWith("/watch/tv-app");
	});

	test("the Watch mode profile menu opens watch parties and device downloads", () => {
		granted.add("playback.download_device");
		renderWithClient(<WatchTopBar pathname="/watch" profile={null} />);
		fireEvent.click(screen.getByLabelText("Profile"));
		fireEvent.click(screen.getByText("Watch parties"));
		expect(push).toHaveBeenCalledWith("/watch/parties");
		fireEvent.click(screen.getByLabelText("Profile"));
		fireEvent.click(screen.getByText("On this device"));
		expect(push).toHaveBeenCalledWith("/offline");
		granted.delete("playback.download_device");
	});

	test("device downloads stay out of the menu without the permission", () => {
		renderWithClient(<WatchTopBar pathname="/watch" profile={null} />);
		fireEvent.click(screen.getByLabelText("Profile"));
		expect(screen.getByText("Watch parties")).toBeTruthy();
		expect(screen.queryByText("On this device")).toBeNull();
	});
});
