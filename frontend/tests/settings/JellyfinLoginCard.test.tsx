import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import JellyfinLoginCard from "@/components/settings/JellyfinLoginCard";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn() } }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const get = vi.mocked(api.get);

beforeEach(() => {
	get.mockReset();
	get.mockResolvedValue({
		data: { username: "kinora", password: "generated-secret", port: 8096 },
	});
});

function renderCard(
	state: string,
	message: string,
	onRetry = vi.fn(),
	linked = false,
) {
	renderWithClient(
		<JellyfinLoginCard
			status={{ state, message }}
			linked={linked}
			onRetry={onRetry}
			retrying={false}
		/>,
	);
	return onRetry;
}

describe("JellyfinLoginCard", () => {
	test("an unreachable Jellyfin shows its message and a Try again button that restarts linking", async () => {
		const onRetry = renderCard("unreachable", "Jellyfin did not answer.");
		expect(
			await screen.findByText("Jellyfin did not answer."),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Try again" }));
		expect(onRetry).toHaveBeenCalledTimes(1);
	});

	test("a waiting Jellyfin has no Try again button", async () => {
		renderCard("waiting", "Waiting for Jellyfin to start");
		expect(
			await screen.findByText("Waiting for Jellyfin to start"),
		).toBeTruthy();
		expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
	});

	test("the password stays hidden until revealed", async () => {
		renderCard("waiting", "Waiting for Jellyfin to start");
		const show = await screen.findByRole("button", {
			name: "Show password",
		});
		expect(screen.queryByText("generated-secret")).toBeNull();
		fireEvent.click(show);
		expect(screen.getByText("generated-secret")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
		expect(screen.queryByText("generated-secret")).toBeNull();
	});
});
