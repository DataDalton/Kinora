import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { renderWithClient } from "../renderWithClient";

const { get, put, post } = vi.hoisted(() => ({
	get: vi.fn(),
	put: vi.fn(),
	post: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
	api: { get, put, post },
	default: { get, put, post },
}));

import NetworkSection from "@/components/settings/NetworkSection";

const SERVER_ID = "0b6f3c1e-2a4d-4e5f-8a9b-1c2d3e4f5a6b";

function settings(overrides: Record<string, unknown> = {}) {
	return {
		serverId: SERVER_ID,
		name: "",
		defaultName: "nas",
		publicAddress: "",
		localName: "",
		defaultLocalName: "kinora",
		localHost: "kinora.local",
		cloudflareTokenSet: false,
		localAddresses: ["https://192.168.1.20", "https://[fd12::20]"],
		announcerRunning: true,
		announcerSupported: true,
		rootCertificateSha256: null,
		gatewayAddresses: [],
		onlyGatewayAddresses: false,
		...overrides,
	};
}

describe("network settings", () => {
	beforeEach(() => {
		get.mockReset();
		put.mockReset();
		post.mockReset();
	});
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	test("lists the .local name and LAN addresses", async () => {
		get.mockResolvedValue({ data: settings() });
		renderWithClient(<NetworkSection />);
		expect(await screen.findByText("https://[fd12::20]")).toBeTruthy();
		expect(screen.getByText("https://kinora.local")).toBeTruthy();
		expect(screen.getByText(/follows the server/)).toBeTruthy();
		expect(screen.getByText(/DHCP reservation/)).toBeTruthy();
		expect(
			(screen.getByLabelText("Server name") as HTMLInputElement)
				.placeholder,
		).toBe("nas");
		expect(
			(screen.getByRole("button", { name: "Check" }) as HTMLButtonElement)
				.disabled,
		).toBe(true);
	});

	test("shows the certificate fingerprint the TV app pins", async () => {
		get.mockResolvedValue({
			data: settings({ rootCertificateSha256: "ab12".repeat(16) }),
		});
		renderWithClient(<NetworkSection />);
		const fingerprint = await screen.findByLabelText(/^Fingerprint /);
		expect(fingerprint.textContent).toContain(
			"AB12 AB12 AB12 AB12 AB12 AB12 AB12 AB12",
		);
		expect(fingerprint.querySelectorAll("p")).toHaveLength(2);
		expect(screen.queryByText(/could not be read from Caddy/)).toBeNull();
	});

	test("says when the certificate cannot be read", async () => {
		get.mockResolvedValue({ data: settings() });
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(/could not be read from Caddy/),
		).toBeTruthy();
	});

	test("warns when every device arrives from a Docker gateway", async () => {
		get.mockResolvedValue({
			data: settings({
				gatewayAddresses: ["172.19.0.1"],
				onlyGatewayAddresses: true,
			}),
		});
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(
				/Every device reaches the server from 172\.19\.0\.1/,
			),
		).toBeTruthy();
	});

	test("stays quiet when real device addresses arrive", async () => {
		get.mockResolvedValue({
			data: settings({ gatewayAddresses: ["172.19.0.1"] }),
		});
		renderWithClient(<NetworkSection />);
		await screen.findByText("https://[fd12::20]");
		expect(
			screen.queryByText(/Every device reaches the server/),
		).toBeNull();
	});

	test("explains a Docker Desktop host", async () => {
		get.mockResolvedValue({
			data: settings({ announcerSupported: false, localAddresses: [] }),
		});
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(/runs in a virtual machine/),
		).toBeTruthy();
	});

	test("saves the public address", async () => {
		get.mockResolvedValue({ data: settings() });
		put.mockResolvedValue({
			data: settings({ publicAddress: "https://watch.example.com" }),
		});
		renderWithClient(<NetworkSection />);
		const field = (await screen.findByLabelText(
			"Public address",
		)) as HTMLInputElement;
		fireEvent.change(field, { target: { value: "watch.example.com" } });
		fireEvent.click(screen.getAllByRole("button", { name: "Save" })[2]);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/server/network", {
				publicAddress: "watch.example.com",
			}),
		);
		await waitFor(() =>
			expect(field.value).toBe("https://watch.example.com"),
		);
	});

	test("checks the public address from the server and from this browser", async () => {
		get.mockResolvedValue({
			data: settings({
				publicAddress: "https://watch.example.com",
			}),
		});
		post.mockResolvedValue({
			data: {
				publicAddress: "https://watch.example.com",
				host: "watch.example.com",
				ipv4: ["203.0.113.5"],
				ipv6: ["2001:db8::5"],
				resolves: true,
				answers: true,
				sameServer: true,
				detail: "https://watch.example.com answers as this server.",
			},
		});
		const fetchMock = vi.fn(async () => ({
			ok: true,
			json: async () => ({ serverId: SERVER_ID }),
		}));
		vi.stubGlobal("fetch", fetchMock);
		renderWithClient(<NetworkSection />);
		fireEvent.click(await screen.findByRole("button", { name: "Check" }));
		expect(
			await screen.findByText(
				"watch.example.com resolves to 203.0.113.5, 2001:db8::5.",
			),
		).toBeTruthy();
		expect(
			await screen.findByText(
				"This browser reaches https://watch.example.com and finds this server.",
			),
		).toBeTruthy();
		expect(fetchMock).toHaveBeenCalledWith(
			"https://watch.example.com/api/v1/server/identity",
			expect.objectContaining({ cache: "no-store" }),
		);
	});

	test("reports another server answering at the public address", async () => {
		get.mockResolvedValue({
			data: settings({ publicAddress: "https://watch.example.com" }),
		});
		post.mockResolvedValue({
			data: {
				publicAddress: "https://watch.example.com",
				host: "watch.example.com",
				ipv4: ["203.0.113.5"],
				ipv6: [],
				resolves: true,
				answers: true,
				sameServer: false,
				detail: "https://watch.example.com answers as a different Kinora server.",
			},
		});
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => ({
				ok: true,
				json: async () => ({ serverId: "other" }),
			})),
		);
		renderWithClient(<NetworkSection />);
		fireEvent.click(await screen.findByRole("button", { name: "Check" }));
		expect(
			await screen.findByText(/a different Kinora server answers there/),
		).toBeTruthy();
	});

	test("saves the local name", async () => {
		get.mockResolvedValue({ data: settings() });
		put.mockResolvedValue({
			data: settings({ localName: "den", localHost: "den.local" }),
		});
		renderWithClient(<NetworkSection />);
		const field = (await screen.findByLabelText(
			"Local name",
		)) as HTMLInputElement;
		expect(field.placeholder).toBe("kinora");
		fireEvent.change(field, { target: { value: "den" } });
		fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/server/network", {
				localName: "den",
			}),
		);
		expect(await screen.findByText("https://den.local")).toBeTruthy();
	});

	test("says when another server already has the local name", async () => {
		get.mockResolvedValue({
			data: settings({ localHost: "kinora-2.local" }),
		});
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(
				/already answers to kinora\.local, so this one uses kinora-2\.local/,
			),
		).toBeTruthy();
	});

	test("offers the certificate download with steps for each device", async () => {
		get.mockResolvedValue({
			data: settings({ rootCertificateSha256: "ab12".repeat(16) }),
		});
		renderWithClient(<NetworkSection />);
		const link = (await screen.findByRole("link", {
			name: /Download certificate/,
		})) as HTMLAnchorElement;
		expect(link.getAttribute("href")).toMatch(
			/\/server\/root-certificate$/,
		);
		expect(
			screen.getByText(/Trusted Root Certification Authorities/),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("tab", { name: "iPhone and iPad" }));
		expect(screen.getByText(/Certificate Trust Settings/)).toBeTruthy();
	});

	test("shows where the domain points, the port and the certificate", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/server/network/access"
				? {
						data: {
							host: "watch.example.com",
							dns: {
								scope: "internet",
								addresses: ["203.0.113.5"],
								publicAddress: "203.0.113.5",
								pointsHere: true,
							},
							port: {
								mapping: {
									state: "taken",
									error: "Another device already has port 443 on the router.",
								},
								answers: false,
							},
							certificate: {
								kind: "kinora",
								issuer: "Kinora",
								expiresAt: null,
								failure:
									"Let's Encrypt couldn't reach this server. Forward port 443 on the router to it.",
							},
							cloudflare: { tokenSet: false, record: null },
						},
					}
				: {
						data: settings({
							publicAddress: "https://watch.example.com",
						}),
					},
		);
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(
				"watch.example.com points at this server's public address, 203.0.113.5.",
			),
		).toBeTruthy();
		expect(
			screen.getByText(
				"Another device already has port 443 on the router.",
			),
		).toBeTruthy();
		expect(
			screen.getByText(/couldn't be confirmed from inside/),
		).toBeTruthy();
		expect(
			screen.getByText(/Kinora's own certificate for now/),
		).toBeTruthy();
		expect(
			screen.getByText(/Forward port 443 on the router to it/),
		).toBeTruthy();
	});

	test("a domain at home says it works at home only", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/server/network/access"
				? {
						data: {
							host: "watch.example.com",
							dns: {
								scope: "home",
								addresses: ["192.168.1.20"],
								publicAddress: null,
								pointsHere: true,
							},
							port: { mapping: { state: "off" }, answers: null },
							certificate: {
								kind: "kinora",
								issuer: "Kinora",
								expiresAt: null,
								failure: null,
							},
						},
					}
				: {
						data: settings({
							publicAddress: "https://watch.example.com",
						}),
					},
		);
		renderWithClient(<NetworkSection />);
		expect(
			await screen.findByText(
				/on the home network, so it works on devices at home only/,
			),
		).toBeTruthy();
		expect(
			screen.getByText(/Devices that trust this server show the padlock/),
		).toBeTruthy();
	});

	test("saves and removes the Cloudflare token", async () => {
		get.mockResolvedValue({ data: settings({ cloudflareTokenSet: true }) });
		put.mockResolvedValue({
			data: settings({ cloudflareTokenSet: false }),
		});
		renderWithClient(<NetworkSection />);
		fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/server/network", {
				cloudflareToken: "",
			}),
		);
	});
});
