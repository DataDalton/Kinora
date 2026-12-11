"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import { createPortal } from "react-dom";
import {
	createDeviceController,
	type RemoteController,
} from "@/lib/remote/controllers";
import { useRemotePresence } from "@/lib/remote/RemotePresenceContext";
import { useRemoteIdleSource } from "@/lib/remote/usePlayerSources";
import { useRemoteDevices } from "@/lib/remote/useRemoteDevices";
import PlayOnButton from "./PlayOnButton";
import { KindIcon } from "./KindIcon";

// The remote opens only after a device is chosen, so its code loads then.
const RemoteControlView = dynamic(() => import("./RemoteControlView"), {
	ssr: false,
});

// Watch mode's part of play on another device. The tab registers as a device so others can
// start items on it, the top bar names the device playing for this account, and the Play on
// button opens the remote for any device.
export default function WatchRemoteControls() {
	const remote = useRemotePresence();
	useRemoteIdleSource();
	const { devices } = useRemoteDevices(remote !== null);
	const [controller, setController] = useState<RemoteController | null>(null);
	if (!remote) return null;

	const playing = devices.find((device) => device.state?.playing);

	return (
		<>
			{playing && (
				<button
					type="button"
					onClick={() =>
						setController(
							createDeviceController(remote.presence, playing),
						)
					}
					className="watch-focus flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer min-w-0"
					style={{ maxWidth: 280 }}
					title={`Now playing on ${playing.name}`}
					aria-label={`Now playing on ${playing.name}`}
				>
					<KindIcon
						kind={playing.kind}
						className="w-4 h-4 shrink-0 text-primary"
					/>
					<span className="truncate">
						<span className="hidden sm:inline">
							Now playing on{" "}
						</span>
						{playing.name}
					</span>
				</button>
			)}
			<PlayOnButton
				className="watch-focus p-2 rounded-lg text-white/70 hover:text-white hover:bg-white/10 transition cursor-pointer"
				menuStyle={{ top: 64, right: "var(--watch-gutter)" }}
			/>
			{controller &&
				createPortal(
					<RemoteControlView
						key={controller.key}
						controller={controller}
						onClose={() => setController(null)}
					/>,
					document.body,
				)}
		</>
	);
}
