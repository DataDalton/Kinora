import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import PartyPanel from "@/components/party/PartyPanel";
import type { PartySnapshot } from "@/lib/party/api";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";

vi.mock("@/lib/party/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/party/api")>();
	return {
		...actual,
		getInviteLink: vi.fn(async () => ({
			inviteUrl: "http://kinora.test/party/7.abc",
			qrCode: null,
		})),
	};
});

function makeRoom(kind: "host" | "guest") {
	const sent: Array<Record<string, unknown>> = [];
	const transport: PartyTransport = {
		send: (message) => {
			sent.push(message as Record<string, unknown>);
			return true;
		},
		subscribe: () => () => {},
		onOpen: () => () => {},
		isOpen: () => false,
	};
	const snapshot: PartySnapshot = {
		party: {
			id: 7,
			title: "Heat",
			mediaType: "movie",
			mediaId: 3,
			hostName: "ana",
			hostUserId: 1,
			locked: false,
			hasPin: false,
			guestControl: false,
			quality: "720",
			createdAt: null,
			active: true,
			rules: {
				allowGuests: true,
				guestControl: false,
				quality: "720",
				endWhenHostLeaves: true,
				maxGuests: 8,
				locked: false,
				hasPin: false,
			},
		},
		me: {
			memberId: kind === "host" ? 1 : 2,
			kind,
			name: kind === "host" ? "ana" : "Sam",
			canControl: kind === "host",
			isHost: kind === "host",
		},
		state: { paused: true, position: 0, rate: 1, at: 0, seq: 0, by: null },
		serverTime: 0,
		members: [
			{ id: 1, kind: "host", name: "ana", joined: true, watching: true },
			{ id: 2, kind: "guest", name: "Sam", joined: true, watching: true },
		],
		chat: [],
	};
	return { room: new PartyRoom(snapshot, transport), sent };
}

describe("PartyPanel", () => {
	it("gives the host the party settings and a remove button per person", () => {
		const { room } = makeRoom("host");
		render(<PartyPanel room={room} onClose={() => {}} />);
		expect(screen.getByRole("tab", { name: /Party/ })).toBeTruthy();
		fireEvent.click(screen.getByRole("tab", { name: /People/ }));
		expect(screen.getByLabelText("Remove Sam")).toBeTruthy();
	});

	it("shows a guest chat and people only, and sends chat and reactions", () => {
		const { room, sent } = makeRoom("guest");
		room.start();
		render(<PartyPanel room={room} onClose={() => {}} />);
		expect(screen.queryByRole("tab", { name: /Party/ })).toBeNull();
		fireEvent.change(screen.getByLabelText("Chat message"), {
			target: { value: "hello" },
		});
		fireEvent.click(screen.getByLabelText("Send"));
		fireEvent.click(screen.getByLabelText("Funny"));
		expect(sent).toContainEqual({
			type: "party_chat",
			partyId: 7,
			text: "hello",
		});
		expect(
			sent.find((message) => message.type === "party_reaction"),
		).toMatchObject({ kind: "laugh" });
		fireEvent.click(screen.getByRole("tab", { name: /People/ }));
		expect(screen.queryByLabelText("Remove Sam")).toBeNull();
		room.stop();
	});

	it("closes on Escape", () => {
		const { room } = makeRoom("guest");
		const onClose = vi.fn();
		render(<PartyPanel room={room} onClose={onClose} />);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(onClose).toHaveBeenCalled();
	});
});
