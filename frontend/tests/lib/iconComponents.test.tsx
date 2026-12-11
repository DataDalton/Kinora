import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import SignedInDevices from "@/components/SignedInDevices";
import ProfileAvatar from "@/components/watch/ProfileAvatar";
import { listSessions, type UserSession } from "@/lib/api/sessions";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api/sessions", async (importOriginal) => {
	const original =
		await importOriginal<typeof import("@/lib/api/sessions")>();
	return { ...original, listSessions: vi.fn() };
});

const NOW = new Date().toISOString();

function session(
	id: string,
	deviceName: string,
	kind = "browser",
): UserSession {
	return {
		id,
		deviceName,
		browser: "Browser",
		os: "System",
		ipAddress: null,
		kind,
		createdAt: NOW,
		lastSeenAt: NOW,
		current: id === "current",
	};
}

beforeEach(() => {
	vi.mocked(listSessions).mockResolvedValue([
		session("current", "Windows computer"),
		session("phone", "iPhone"),
		session("tablet", "Android tablet"),
		session("unknown", "Unknown device"),
		session("tv", "Samsung TV", "tv"),
	]);
});

// The lucide icon name drawn in the row of a device.
function deviceIconName(deviceName: string) {
	const row = screen.getByText(deviceName).closest("li")!;
	const icon = row.querySelector("svg")!;
	return Array.from(icon.classList).find(
		(name) => name.startsWith("lucide-") && name !== "lucide-icon",
	);
}

describe("device icons", () => {
	test("each device kind draws its own icon", async () => {
		renderWithClient(<SignedInDevices />);
		await screen.findByText("iPhone");
		expect(deviceIconName("Windows computer")).toBe("lucide-laptop");
		expect(deviceIconName("iPhone")).toBe("lucide-smartphone");
		expect(deviceIconName("Android tablet")).toBe("lucide-tablet");
		expect(deviceIconName("Unknown device")).toBe(
			"lucide-monitor-smartphone",
		);
		expect(deviceIconName("Samsung TV")).toBe("lucide-tv");
	});
});

describe("profile avatar", () => {
	test("draws the named avatar sized to the tile", () => {
		const { container } = render(
			<ProfileAvatar avatar="cat" color="#ef4444" size={40} />,
		);
		const icon = container.querySelector("svg")!;
		expect(icon.classList.contains("lucide-cat")).toBe(true);
		expect(icon.style.width).toBe("22px");
		expect(icon.style.height).toBe("22px");
	});

	test("an unknown avatar draws the person icon", () => {
		const { container } = render(
			<ProfileAvatar avatar="not-an-avatar" color="#ef4444" size={20} />,
		);
		expect(
			container.querySelector("svg")!.classList.contains("lucide-user"),
		).toBe(true);
	});
});
