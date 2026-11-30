import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { getConnectionSafety, getGluetunStatus } from "@/lib/api/downloads";
import ConnectionSafetyBanner from "@/app/downloads/components/ConnectionSafetyBanner";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api/downloads", () => ({
	getConnectionSafety: vi.fn(),
	getGluetunStatus: vi.fn(),
	gluetunControl: vi.fn(),
	gluetunSyncPort: vi.fn(),
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

// Documentation ranges, so neither address belongs to anyone.
const KINORA_IP = "203.0.113.7";
const EXIT_IP = "198.51.100.9";

beforeEach(() => {
	vi.mocked(getConnectionSafety).mockResolvedValue({
		severity: "ok",
		message: "Downloads go through the VPN",
		kinora_public_ip: KINORA_IP,
		client_public_ip: EXIT_IP,
	} as never);
	vi.mocked(getGluetunStatus).mockResolvedValue({
		configured: false,
	} as never);
});

describe("ConnectionSafetyBanner", () => {
	test("public IP addresses stay hidden until each one is revealed", async () => {
		renderWithClient(<ConnectionSafetyBanner canControl={false} />);
		await screen.findByText("Downloads go through the VPN");
		expect(screen.queryByText(KINORA_IP)).toBeNull();
		expect(screen.queryByText(EXIT_IP)).toBeNull();

		fireEvent.click(screen.getByRole("button", { name: "Show Kinora IP" }));
		expect(screen.getByText(KINORA_IP)).toBeTruthy();
		expect(screen.queryByText(EXIT_IP)).toBeNull();

		fireEvent.click(screen.getByRole("button", { name: "Show exit IP" }));
		expect(screen.getByText(EXIT_IP)).toBeTruthy();
	});
});
