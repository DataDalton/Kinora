import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshListCard from "@/components/settings/mesh/MeshListCard";
import MeshNodeCard from "@/components/settings/mesh/MeshNodeCard";
import { meshPortProblem } from "@/components/settings/mesh/meshUtils";
import type { PortState } from "@/types/downloads";
import { renderWithClient } from "../renderWithClient";
import { makeOverview } from "./meshFixtures";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), put: vi.fn(), post: vi.fn() },
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const post = vi.mocked(api.post);

const noPort = { configured: null, open: false, mode: "manual" as const };

beforeEach(() => {
	// jsdom has no scrollIntoView, which the port field calls before taking focus.
	Element.prototype.scrollIntoView = vi.fn();
	post.mockReset();
	toast.error.mockReset();
});

describe("mesh port before joining", () => {
	test("a manual setup without a port needs one, and an automatic one does not", () => {
		expect(meshPortProblem(makeOverview({ port: noPort }))?.title).toBe(
			"Set the mesh port first",
		);
		expect(
			meshPortProblem(
				makeOverview({ port: { ...noPort, mode: "automatic" } }),
			),
		).toBeNull();
	});

	test("only a reachable port lets this instance join", () => {
		const withState = (state: PortState) =>
			meshPortProblem(
				makeOverview({
					port: {
						configured: 5078,
						open: true,
						mode: "manual",
						state,
					},
				}),
			);
		expect(withState("reachable")).toBeNull();
		expect(withState("not_forwarded")?.title).toBe(
			"The mesh port isn't reachable",
		);
		expect(withState("blocked")?.title).toBe(
			"The mesh port isn't reachable",
		);
		expect(withState("checking")?.title).toBe(
			"The mesh port is still being checked",
		);
	});

	test("joining a mesh without a port sends the user to the port field", () => {
		const onNeedPort = vi.fn();
		renderWithClient(
			<MeshListCard
				meshes={[]}
				globalOn={false}
				portProblem={meshPortProblem(makeOverview({ port: noPort }))}
				onNeedPort={onNeedPort}
			/>,
		);
		fireEvent.change(screen.getByPlaceholderText("Paste an invite code"), {
			target: { value: "invite" },
		});
		fireEvent.click(screen.getByRole("button", { name: /Join/ }));

		expect(post).not.toHaveBeenCalled();
		expect(onNeedPort).toHaveBeenCalledTimes(1);
		expect(toast.error).toHaveBeenCalledWith(
			"Set the mesh port first",
			expect.anything(),
		);
	});

	test("creating a mesh with an unforwarded port is blocked with the reason", () => {
		const onNeedPort = vi.fn();
		renderWithClient(
			<MeshListCard
				meshes={[]}
				globalOn={false}
				portProblem={meshPortProblem(
					makeOverview({
						port: {
							configured: 5078,
							open: true,
							mode: "manual",
							state: "not_forwarded",
							error: "Connections from the internet don't arrive",
						},
					}),
				)}
				onNeedPort={onNeedPort}
			/>,
		);
		fireEvent.change(screen.getByPlaceholderText("Mesh name"), {
			target: { value: "Friends" },
		});
		fireEvent.click(screen.getByRole("button", { name: /Create/ }));

		expect(post).not.toHaveBeenCalled();
		expect(onNeedPort).toHaveBeenCalledTimes(1);
		expect(toast.error).toHaveBeenCalledWith(
			"The mesh port isn't reachable",
			{ description: "Connections from the internet don't arrive" },
		);
	});

	test("the port field says why it is needed and takes focus", () => {
		renderWithClient(
			<MeshNodeCard
				overview={makeOverview({
					port: noPort,
					node: {
						running: false,
						host: null,
						port: null,
						error: null,
					},
				})}
				portRequested
			/>,
		);
		const input = screen.getByPlaceholderText(
			"A forwarded port, such as 51413",
		);
		expect(input.getAttribute("aria-invalid")).toBe("true");
		expect(document.activeElement).toBe(input);
		expect(
			screen.getByText(
				"Enter the mesh port and save it, then join again.",
			),
		).toBeTruthy();
	});

	test("a port the VPN refused shows Blocked and why", () => {
		renderWithClient(
			<MeshNodeCard
				overview={makeOverview({
					port: {
						configured: 5078,
						open: false,
						mode: "manual",
						state: "blocked",
						error: "The VPN refused to open it",
					},
					node: {
						running: false,
						host: null,
						port: null,
						error: null,
					},
				})}
			/>,
		);
		expect(screen.getByText("The VPN refused to open it")).toBeTruthy();
		expect(screen.getByText("Blocked")).toBeTruthy();
	});
});
