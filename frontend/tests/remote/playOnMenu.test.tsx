import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AxiosError, AxiosHeaders } from "axios";
import { beforeEach, describe, expect, test, vi } from "vitest";
import PlayOnButton, {
	type PlayOnItem,
} from "@/components/remote/PlayOnButton";
import WatchRemoteControls from "@/components/remote/WatchRemoteControls";
import { listRemoteDevices, sendRemoteCommand } from "@/lib/remote/api";
import {
	OWN_DEVICE_ID,
	PresenceWrapper,
	makeDevice,
	makePresence,
	playingState,
} from "./remoteSupport";

vi.mock("@/lib/remote/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/remote/api")>();
	return {
		...actual,
		listRemoteDevices: vi.fn(),
		sendRemoteCommand: vi.fn(() => Promise.resolve()),
	};
});
// Casting is covered in castAndAirPlay.test.tsx. Here the SDK reports it unavailable.
vi.mock("@/lib/remote/castSdk", async (importOriginal) => {
	const actual =
		await importOriginal<typeof import("@/lib/remote/castSdk")>();
	return { ...actual, loadCastSdk: vi.fn(() => Promise.resolve(false)) };
});

const listDevices = vi.mocked(listRemoteDevices);
const sendCommand = vi.mocked(sendRemoteCommand);

const ITEM: PlayOnItem = {
	mediaType: "episode",
	mediaId: 41,
	getPosition: () => 615.4,
	audioIndex: 1,
	subtitleIndex: null,
};

function renderButton(item: PlayOnItem | null = ITEM) {
	const { presence, transport } = makePresence();
	const onHandoff = vi.fn();
	render(
		<PresenceWrapper presence={presence}>
			<PlayOnButton
				className=""
				menuStyle={{}}
				item={item}
				onHandoff={onHandoff}
			/>
		</PresenceWrapper>,
	);
	return { presence, transport, onHandoff };
}

beforeEach(() => {
	listDevices.mockReset();
	sendCommand.mockReset();
	sendCommand.mockResolvedValue(undefined);
});

describe("play on menu", () => {
	test("lists the account's other devices and leaves this one out", async () => {
		listDevices.mockResolvedValue([
			makeDevice({ state: playingState({ paused: true }) }),
			makeDevice({
				deviceId: "phone-device-01",
				name: "Pixel",
				kind: "phone",
			}),
			makeDevice({
				deviceId: OWN_DEVICE_ID,
				name: "This browser",
				kind: "browser",
			}),
		]);
		renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		expect(await screen.findByText("Living room TV")).toBeTruthy();
		expect(screen.getByText("Paused, Pilot")).toBeTruthy();
		expect(screen.getByText("Pixel")).toBeTruthy();
		expect(screen.getByText("Ready to play")).toBeTruthy();
		expect(screen.queryByText("This browser")).toBeNull();
		expect(screen.queryByText("Chromecast")).toBeNull();
		expect(screen.queryByText("AirPlay")).toBeNull();
	});

	test("an empty list explains how devices appear", async () => {
		listDevices.mockResolvedValue([]);
		renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		expect(
			await screen.findByText(/No other devices have Kinora open/),
		).toBeTruthy();
	});

	test("choosing a device sends it the item at the current position and opens the remote", async () => {
		listDevices.mockResolvedValue([makeDevice()]);
		const { onHandoff } = renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		fireEvent.click(await screen.findByText("Living room TV"));
		await waitFor(() =>
			expect(sendCommand).toHaveBeenCalledWith("tv-device-0001", {
				command: "load",
				mediaType: "episode",
				mediaId: 41,
				position: 615.4,
				fromDeviceId: OWN_DEVICE_ID,
			}),
		);
		expect(onHandoff).toHaveBeenCalledTimes(1);
		expect(
			await screen.findByRole("dialog", {
				name: "Remote control for Living room TV",
			}),
		).toBeTruthy();
		expect(screen.queryByRole("dialog", { name: "Play on" })).toBeNull();
	});

	test("a refused handoff keeps playing here and says why", async () => {
		listDevices.mockResolvedValue([makeDevice()]);
		sendCommand.mockRejectedValueOnce(
			new AxiosError("limited", "ERR_BAD_REQUEST", undefined, undefined, {
				status: 429,
				statusText: "",
				headers: {},
				config: { headers: new AxiosHeaders() },
				data: {},
			}),
		);
		const { onHandoff } = renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		fireEvent.click(await screen.findByText("Living room TV"));
		expect((await screen.findByRole("alert")).textContent).toMatch(
			/Too many commands/,
		);
		expect(onHandoff).not.toHaveBeenCalled();
	});

	test("devices joining and leaving update the open menu", async () => {
		listDevices.mockResolvedValueOnce([makeDevice()]);
		const { transport } = renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		await screen.findByText("Living room TV");

		transport.emit({
			type: "remote_device_state",
			device: makeDevice({ state: playingState() }),
		});
		expect(await screen.findByText("Playing Pilot")).toBeTruthy();

		listDevices.mockResolvedValueOnce([]);
		transport.emit({ type: "remote_devices_changed" });
		await waitFor(() =>
			expect(screen.queryByText("Living room TV")).toBeNull(),
		);
	});

	test("Escape closes the menu", async () => {
		listDevices.mockResolvedValue([]);
		renderButton();
		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		expect(screen.getByRole("dialog", { name: "Play on" })).toBeTruthy();
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByRole("dialog", { name: "Play on" })).toBeNull();
	});
});

describe("watch mode remote controls", () => {
	test("names the device playing and opens its remote", async () => {
		listDevices.mockResolvedValue([makeDevice({ state: playingState() })]);
		const { presence, transport } = makePresence();
		render(
			<PresenceWrapper presence={presence}>
				<WatchRemoteControls />
			</PresenceWrapper>,
		);
		// The Watch mode tab registers itself as an idle device.
		expect(transport.ofType("device_hello")).toHaveLength(1);
		const chip = await screen.findByRole("button", {
			name: /Now playing on Living room TV/,
		});
		fireEvent.click(chip);
		expect(
			await screen.findByRole("dialog", {
				name: "Remote control for Living room TV",
			}),
		).toBeTruthy();
		expect(screen.getByText("Pilot")).toBeTruthy();
	});

	test("a load command on an idle Watch tab opens the player", () => {
		listDevices.mockResolvedValue([]);
		const { presence, transport } = makePresence();
		const navigate = vi.fn();
		render(
			<PresenceWrapper presence={presence} navigate={navigate}>
				<WatchRemoteControls />
			</PresenceWrapper>,
		);
		transport.emit({
			type: "remote_command",
			deviceId: OWN_DEVICE_ID,
			command: {
				command: "load",
				mediaType: "movie",
				mediaId: 7,
				position: 95.6,
			},
		});
		expect(navigate).toHaveBeenCalledWith("/play/movie/7?t=95");
	});

	test("renders nothing outside the realtime provider", () => {
		const { container } = render(<WatchRemoteControls />);
		expect(container.innerHTML).toBe("");
	});
});
