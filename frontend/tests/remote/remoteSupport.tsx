import type { ReactNode } from "react";
import type { RealtimeMessage } from "@/lib/realtime";
import { RemotePresence, type PresenceTransport } from "@/lib/remote/presence";
import { RemotePresenceProvider } from "@/lib/remote/RemotePresenceContext";
import {
	IDLE_STATE,
	type RemoteDevice,
	type RemoteState,
} from "@/lib/remote/types";

// Stands in for the realtime client. Sent messages are recorded, and emit delivers a
// message from the server.
export class FakeTransport implements PresenceTransport {
	sent: Array<Record<string, unknown>> = [];
	open = true;
	private handlers = new Set<(message: RealtimeMessage) => void>();
	private openHandlers = new Set<() => void>();

	send = (message: object) => {
		if (!this.open) return false;
		this.sent.push(message as Record<string, unknown>);
		return true;
	};

	subscribe = (handler: (message: RealtimeMessage) => void) => {
		this.handlers.add(handler);
		return () => {
			this.handlers.delete(handler);
		};
	};

	onOpen = (handler: () => void) => {
		this.openHandlers.add(handler);
		return () => {
			this.openHandlers.delete(handler);
		};
	};

	isOpen = () => this.open;

	emit(message: RealtimeMessage): void {
		this.handlers.forEach((handler) => handler(message));
	}

	reopen(): void {
		this.open = true;
		this.openHandlers.forEach((handler) => handler());
	}

	ofType(type: string): Array<Record<string, unknown>> {
		return this.sent.filter((message) => message.type === type);
	}
}

export const OWN_DEVICE_ID = "own-device-0001";

export function makePresence(): {
	presence: RemotePresence;
	transport: FakeTransport;
} {
	const presence = new RemotePresence({
		deviceId: OWN_DEVICE_ID,
		name: "Chrome on Windows",
		kind: "browser",
		capabilities: {},
	});
	const transport = new FakeTransport();
	presence.start(transport);
	return { presence, transport };
}

// Answers the hello the way the server does, so state reports start flowing.
export function acceptHello(transport: FakeTransport): void {
	transport.emit({
		type: "device_registered",
		deviceId: OWN_DEVICE_ID,
		heartbeatSeconds: 15,
	});
}

export function sendCommand(
	transport: FakeTransport,
	command: Record<string, unknown>,
): void {
	transport.emit({
		type: "remote_command",
		deviceId: OWN_DEVICE_ID,
		command,
	});
}

export function PresenceWrapper({
	presence,
	navigate = () => {},
	children,
}: {
	presence: RemotePresence;
	navigate?: (path: string) => void;
	children: ReactNode;
}) {
	return (
		<RemotePresenceProvider value={{ presence, navigate }}>
			{children}
		</RemotePresenceProvider>
	);
}

export function playingState(
	overrides: Partial<RemoteState> = {},
): RemoteState {
	return {
		...IDLE_STATE,
		playing: true,
		mediaType: "episode",
		mediaId: 41,
		title: "Pilot",
		subtitle: "Season 1, episode 1",
		position: 600,
		duration: 3000,
		paused: false,
		volume: 0.8,
		audioTracks: [
			{ index: 1, label: "English" },
			{ index: 2, label: "Japanese" },
		],
		subtitleTracks: [{ index: 3, label: "English" }],
		audioIndex: 1,
		subtitleIndex: null,
		next: { mediaType: "episode", mediaId: 42, title: "Episode 2" },
		...overrides,
	};
}

export function makeDevice(
	overrides: Partial<RemoteDevice> = {},
): RemoteDevice {
	return {
		deviceId: "tv-device-0001",
		name: "Living room TV",
		kind: "tv",
		capabilities: {},
		state: null,
		updatedAt: 1,
		...overrides,
	};
}
