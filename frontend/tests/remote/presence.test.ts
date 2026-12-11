import { afterEach, describe, expect, test, vi } from "vitest";
import {
	MIN_REPORT_GAP_MS,
	POSITION_REPORT_MS,
	type PresenceSource,
} from "@/lib/remote/presence";
import { describeDevice, detectDeviceKind } from "@/lib/remote/identity";
import { IDLE_STATE, type RemoteState } from "@/lib/remote/types";
import {
	OWN_DEVICE_ID,
	acceptHello,
	makePresence,
	playingState,
	sendCommand,
} from "./remoteSupport";

function source(
	priority: number,
	state: RemoteState = IDLE_STATE,
): PresenceSource & { commands: unknown[]; state: RemoteState } {
	const value = {
		priority,
		state,
		commands: [] as unknown[],
		getState: () => value.state,
		onCommand: (command: unknown) => value.commands.push(command),
	};
	return value;
}

afterEach(() => {
	vi.useRealTimers();
});

describe("remote presence", () => {
	test("says hello on the first claim and goodbye on the last release", () => {
		const { presence, transport } = makePresence();
		expect(transport.sent).toEqual([]);
		const releaseWatch = presence.claim(source(1));
		const releasePlayer = presence.claim(source(3));
		expect(transport.ofType("device_hello")).toEqual([
			{
				type: "device_hello",
				deviceId: OWN_DEVICE_ID,
				name: "Chrome on Windows",
				kind: "browser",
				capabilities: {},
			},
		]);
		acceptHello(transport);
		releasePlayer();
		expect(transport.ofType("device_goodbye")).toEqual([]);
		releaseWatch();
		expect(transport.ofType("device_goodbye")).toHaveLength(1);
	});

	test("commands go to the claim with the highest priority", () => {
		const { presence, transport } = makePresence();
		const watch = source(1);
		const player = source(3);
		presence.claim(watch);
		const release = presence.claim(player);
		acceptHello(transport);
		sendCommand(transport, { command: "pause" });
		expect(player.commands).toEqual([{ command: "pause" }]);
		expect(watch.commands).toEqual([]);

		release();
		sendCommand(transport, {
			command: "load",
			mediaType: "movie",
			mediaId: 4,
		});
		expect(watch.commands).toHaveLength(1);

		// Commands for another device id are ignored.
		transport.emit({
			type: "remote_command",
			deviceId: "someone-else-01",
			command: { command: "play" },
		});
		expect(watch.commands).toHaveLength(1);
	});

	test("reports state once registered and spaces position-only updates", () => {
		vi.useFakeTimers();
		const { presence, transport } = makePresence();
		const player = source(3, playingState({ position: 10 }));
		presence.claim(player);
		expect(transport.ofType("device_state")).toEqual([]);
		acceptHello(transport);
		expect(transport.ofType("device_state")).toHaveLength(1);

		player.state = playingState({ position: 11 });
		presence.notify(player);
		expect(transport.ofType("device_state")).toHaveLength(1);

		vi.advanceTimersByTime(POSITION_REPORT_MS);
		presence.notify(player);
		expect(transport.ofType("device_state")).toHaveLength(2);

		// A pause is reported once the short gap passed.
		player.state = playingState({ position: 12, paused: true });
		presence.notify(player);
		vi.advanceTimersByTime(MIN_REPORT_GAP_MS);
		const states = transport.ofType("device_state");
		expect(states).toHaveLength(3);
		expect((states[2].state as RemoteState).paused).toBe(true);

		// A lower priority claim does not report over the player.
		const watch = source(1);
		presence.claim(watch);
		vi.advanceTimersByTime(MIN_REPORT_GAP_MS);
		presence.notify(watch);
		expect(
			(transport.ofType("device_state").at(-1)?.state as RemoteState)
				.title,
		).toBe("Pilot");
	});

	test("sends heartbeats at the interval the server names", () => {
		vi.useFakeTimers();
		const { presence, transport } = makePresence();
		presence.claim(source(1));
		transport.emit({
			type: "device_registered",
			deviceId: OWN_DEVICE_ID,
			heartbeatSeconds: 2,
		});
		vi.advanceTimersByTime(4000);
		expect(transport.ofType("device_heartbeat")).toHaveLength(2);
	});

	test("says hello again after a reconnect and when the server forgot the device", () => {
		vi.useFakeTimers();
		const { presence, transport } = makePresence();
		presence.claim(source(1));
		acceptHello(transport);
		transport.reopen();
		expect(transport.ofType("device_hello")).toHaveLength(2);

		vi.advanceTimersByTime(6000);
		transport.emit({ type: "device_unknown", deviceId: OWN_DEVICE_ID });
		expect(transport.ofType("device_hello")).toHaveLength(3);
		// Repeated answers within the retry time do not flood the socket.
		transport.emit({ type: "device_unknown", deviceId: OWN_DEVICE_ID });
		expect(transport.ofType("device_hello")).toHaveLength(3);
	});

	test("passes every message to listeners", () => {
		const { presence, transport } = makePresence();
		const seen: unknown[] = [];
		const stop = presence.listen((message) => seen.push(message.type));
		transport.emit({ type: "remote_devices_changed" });
		stop();
		transport.emit({ type: "remote_devices_changed" });
		expect(seen).toEqual(["remote_devices_changed"]);
	});
});

describe("device identity", () => {
	test.each([
		[
			"Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
			"phone",
			"Safari on iPhone",
		],
		[
			"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
			"browser",
			"Chrome on Windows",
		],
		[
			"Mozilla/5.0 (SMART-TV; LINUX; Tizen 7.0) AppleWebKit/537.36 (KHTML, like Gecko) 94.0.4606.31/7.0 TV Safari/537.36",
			"tv",
			"Samsung TV",
		],
	])("names %s", (userAgent, kind, name) => {
		expect(detectDeviceKind(userAgent)).toBe(kind);
		expect(describeDevice(userAgent)).toBe(name);
	});
});
