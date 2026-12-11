// Remote controllers drive the remote control view. One kind talks to another Kinora device
// through the API and the realtime socket, the other drives a Chromecast (see cast.ts).

import { listRemoteDevices, sendRemoteCommand } from "./api";
import type { RemotePresence } from "./presence";
import type {
	DeviceKind,
	RemoteCommand,
	RemoteDevice,
	RemoteState,
} from "./types";

export interface RemoteSnapshot {
	state: RemoteState | null;
	// Local time the state arrived, for estimating the position between reports.
	receivedAt: number;
	// The device left, such as when its tab closed.
	gone: boolean;
}

export interface RemoteController {
	key: string;
	name: string;
	kind: DeviceKind | "chromecast";
	subscribe: (listener: () => void) => () => void;
	getSnapshot: () => RemoteSnapshot;
	send: (command: RemoteCommand) => Promise<void>;
	// Ends the connection itself, such as stopping a cast session.
	end?: () => void;
	dispose: () => void;
}

// The position now, moved on by the time since the last report while playing.
export function estimatedPosition(
	snapshot: RemoteSnapshot,
	now: number = Date.now(),
): number {
	const state = snapshot.state;
	if (!state) return 0;
	if (!state.playing || state.paused) return state.position;
	const moved =
		state.position + Math.max(0, now - snapshot.receivedAt) / 1000;
	return state.duration > 0 ? Math.min(moved, state.duration) : moved;
}

// A small store of one snapshot with listeners, shared by the controllers.
export class SnapshotStore {
	private snapshot: RemoteSnapshot;
	private listeners = new Set<() => void>();

	constructor(initial: RemoteSnapshot) {
		this.snapshot = initial;
	}

	get = (): RemoteSnapshot => this.snapshot;

	set(update: Partial<RemoteSnapshot>): void {
		this.snapshot = { ...this.snapshot, ...update };
		this.listeners.forEach((listener) => listener());
	}

	subscribe = (listener: () => void): (() => void) => {
		this.listeners.add(listener);
		return () => {
			this.listeners.delete(listener);
		};
	};
}

// Controls another of the account's devices. State arrives as remote_device_state messages.
export function createDeviceController(
	presence: RemotePresence,
	device: RemoteDevice,
): RemoteController {
	const store = new SnapshotStore({
		state: device.state,
		receivedAt: Date.now(),
		gone: false,
	});
	let checking = false;
	const stopListening = presence.listen((message) => {
		if (message.type === "remote_device_state") {
			const update = message.device as RemoteDevice | undefined;
			if (update?.deviceId === device.deviceId)
				store.set({
					state: update.state,
					receivedAt: Date.now(),
					gone: false,
				});
		} else if (message.type === "remote_devices_changed" && !checking) {
			checking = true;
			listRemoteDevices()
				.then((devices) => {
					const found = devices.find(
						(entry) => entry.deviceId === device.deviceId,
					);
					store.set(
						found
							? {
									state: found.state,
									receivedAt: Date.now(),
									gone: false,
								}
							: { gone: true },
					);
				})
				.catch(() => {})
				.finally(() => {
					checking = false;
				});
		}
	});

	return {
		key: `device:${device.deviceId}`,
		name: device.name,
		kind: device.kind,
		subscribe: store.subscribe,
		getSnapshot: store.get,
		send: (command) =>
			sendRemoteCommand(device.deviceId, {
				...command,
				fromDeviceId: presence.deviceId,
			}),
		dispose: stopListening,
	};
}
