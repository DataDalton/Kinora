// Registers this tab as a play-on device over the realtime socket while a player or Watch
// mode is open, reports what it plays, and passes commands from the account's other devices
// to the player. Several parts of the page can claim the device at once, such as Watch mode
// and the video player on top of it. The claim with the highest priority supplies the state
// and receives the commands.

import type { RealtimeMessage } from "../realtime";
import { currentDeviceId, describeDevice, detectDeviceKind } from "./identity";
import {
	IDLE_STATE,
	type DeviceKind,
	type RemoteCommand,
	type RemoteState,
} from "./types";

export interface PresenceSource {
	priority: number;
	getState: () => RemoteState;
	onCommand: (command: RemoteCommand) => void;
}

// The parts of the realtime client presence uses.
export interface PresenceTransport {
	send: (message: object) => boolean;
	subscribe: (handler: (message: RealtimeMessage) => void) => () => void;
	onOpen: (handler: () => void) => () => void;
	isOpen: () => boolean;
}

export interface PresenceIdentity {
	deviceId: string;
	name: string;
	kind: DeviceKind;
	capabilities: Record<string, unknown>;
}

// Position changes alone are reported at most this often. Pauses, seeks, track and volume
// changes are reported at once.
export const POSITION_REPORT_MS = 5000;
// Changes reported at once are still spaced by at least this much.
export const MIN_REPORT_GAP_MS = 300;
// Heartbeat interval until the server names its own.
const DEFAULT_HEARTBEAT_MS = 15000;
// A hello the server did not recognise is repeated at most this often.
const HELLO_RETRY_MS = 5000;

function discreteKey(state: RemoteState): string {
	return JSON.stringify({ ...state, position: 0 });
}

export function defaultIdentity(): PresenceIdentity {
	return {
		deviceId: currentDeviceId(),
		name: describeDevice(),
		kind: detectDeviceKind(),
		capabilities: {},
	};
}

export class RemotePresence {
	readonly identity: PresenceIdentity;
	private transport: PresenceTransport | null = null;
	private sources: PresenceSource[] = [];
	private unsubscribers: Array<() => void> = [];
	private registered = false;
	private heartbeatMs = DEFAULT_HEARTBEAT_MS;
	private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
	private reportTimer: ReturnType<typeof setTimeout> | null = null;
	private reportDueAt = 0;
	private lastReportAt = 0;
	private lastReportKey: string | null = null;
	private lastHelloAt = 0;
	private listeners = new Set<(message: RealtimeMessage) => void>();

	constructor(identity: PresenceIdentity = defaultIdentity()) {
		this.identity = identity;
	}

	get deviceId(): string {
		return this.identity.deviceId;
	}

	// Connects to the realtime client. Messages sent before this are dropped.
	start(transport: PresenceTransport): void {
		this.stop();
		this.transport = transport;
		this.unsubscribers.push(
			transport.subscribe((message) => this.handleMessage(message)),
			transport.onOpen(() => {
				this.registered = false;
				if (this.sources.length > 0) this.sendHello();
			}),
		);
		if (this.sources.length > 0 && transport.isOpen()) this.sendHello();
	}

	stop(): void {
		this.unsubscribers.forEach((unsubscribe) => unsubscribe());
		this.unsubscribers = [];
		this.stopTimers();
		this.registered = false;
		this.transport = null;
	}

	// Registers a part of the page as the device's player. Returns the release function.
	claim(source: PresenceSource): () => void {
		const wasEmpty = this.sources.length === 0;
		this.sources.push(source);
		if (wasEmpty) this.sendHello();
		else this.report(true);
		return () => {
			const index = this.sources.indexOf(source);
			if (index === -1) return;
			this.sources.splice(index, 1);
			if (this.sources.length === 0) this.sendGoodbye();
			else this.report(true);
		};
	}

	// Called by the active source whenever its state changes.
	notify(source: PresenceSource): void {
		if (this.activeSource() !== source) return;
		this.report(false);
	}

	// Listens to every realtime message, for the device list and remote views.
	listen(listener: (message: RealtimeMessage) => void): () => void {
		this.listeners.add(listener);
		return () => {
			this.listeners.delete(listener);
		};
	}

	isConnected(): boolean {
		return this.transport !== null;
	}

	private activeSource(): PresenceSource | null {
		let best: PresenceSource | null = null;
		for (const source of this.sources) {
			if (!best || source.priority >= best.priority) best = source;
		}
		return best;
	}

	private currentState(): RemoteState {
		return this.activeSource()?.getState() ?? IDLE_STATE;
	}

	private sendHello(): void {
		if (!this.transport) return;
		this.lastHelloAt = Date.now();
		this.lastReportKey = null;
		this.transport.send({
			type: "device_hello",
			deviceId: this.identity.deviceId,
			name: this.identity.name,
			kind: this.identity.kind,
			capabilities: this.identity.capabilities,
		});
	}

	private sendGoodbye(): void {
		this.stopTimers();
		if (this.transport && this.registered) {
			this.transport.send({
				type: "device_goodbye",
				deviceId: this.identity.deviceId,
			});
		}
		this.registered = false;
	}

	private stopTimers(): void {
		if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
		if (this.reportTimer) clearTimeout(this.reportTimer);
		this.heartbeatTimer = null;
		this.reportTimer = null;
	}

	private startHeartbeat(): void {
		if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
		this.heartbeatTimer = setInterval(() => {
			this.transport?.send({
				type: "device_heartbeat",
				deviceId: this.identity.deviceId,
			});
			// A playing item reports its position with every heartbeat at least.
			this.report(false);
		}, this.heartbeatMs);
	}

	// Sends the state when it changed. Position alone waits for POSITION_REPORT_MS.
	private report(force: boolean): void {
		if (!this.transport || !this.registered) return;
		const state = this.currentState();
		const key = discreteKey(state);
		const now = Date.now();
		const discreteChange = force || key !== this.lastReportKey;
		const due = discreteChange
			? this.lastReportAt + MIN_REPORT_GAP_MS
			: this.lastReportAt + POSITION_REPORT_MS;
		if (!discreteChange && (!state.playing || state.paused)) return;
		if (now >= due) {
			if (this.reportTimer) clearTimeout(this.reportTimer);
			this.reportTimer = null;
			this.sendState(state, key, now);
			return;
		}
		// A pending report due later is brought forward for a discrete change.
		if (this.reportTimer && this.reportDueAt > due) {
			clearTimeout(this.reportTimer);
			this.reportTimer = null;
		}
		if (!this.reportTimer) {
			this.reportDueAt = due;
			this.reportTimer = setTimeout(() => {
				this.reportTimer = null;
				this.report(true);
			}, due - now);
		}
	}

	private sendState(state: RemoteState, key: string, now: number): void {
		if (!this.transport) return;
		if (
			this.transport.send({
				type: "device_state",
				deviceId: this.identity.deviceId,
				state,
			})
		) {
			this.lastReportAt = now;
			this.lastReportKey = key;
		}
	}

	private handleMessage(message: RealtimeMessage): void {
		const deviceId = message.deviceId;
		if (deviceId === this.identity.deviceId) {
			if (message.type === "device_registered") {
				this.registered = true;
				const seconds = Number(message.heartbeatSeconds);
				if (Number.isFinite(seconds) && seconds > 0)
					this.heartbeatMs = seconds * 1000;
				this.startHeartbeat();
				this.report(true);
			} else if (message.type === "device_unknown") {
				this.registered = false;
				if (
					this.sources.length > 0 &&
					Date.now() - this.lastHelloAt >= HELLO_RETRY_MS
				)
					this.sendHello();
			} else if (message.type === "remote_command") {
				const command = message.command as RemoteCommand | undefined;
				const source = this.activeSource();
				if (command && source) source.onCommand(command);
			}
		}
		this.listeners.forEach((listener) => {
			try {
				listener(message);
			} catch {
				// One failing listener must not block the others.
			}
		});
	}
}
