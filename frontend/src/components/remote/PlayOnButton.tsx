"use client";

import {
	useEffect,
	useState,
	useSyncExternalStore,
	type CSSProperties,
	type ReactNode,
	type RefObject,
} from "react";
import dynamic from "next/dynamic";
import { createPortal } from "react-dom";
import { Cast } from "lucide-react";
import type { SessionMediaType } from "@/lib/api/playback";
import { useAirPlayAvailable, showAirPlayPicker } from "@/lib/remote/airplay";
import { describeRemoteError, sendRemoteCommand } from "@/lib/remote/api";
import {
	CastError,
	castAddressNote,
	getActiveCast,
	startCasting,
	subscribeActiveCast,
	type CastAddressNote,
} from "@/lib/remote/cast";
import { loadCastSdk } from "@/lib/remote/castSdk";
import {
	createDeviceController,
	type RemoteController,
} from "@/lib/remote/controllers";
import { useRemotePresence } from "@/lib/remote/RemotePresenceContext";
import type { RemoteDevice } from "@/lib/remote/types";
import { useRemoteDevices } from "@/lib/remote/useRemoteDevices";
import { withCleanup } from "@/lib/withCleanup";
// The menu and the remote show only after the button is pressed, so their code loads then.
const PlayOnMenu = dynamic(() => import("./PlayOnMenu"), { ssr: false });
const RemoteControlView = dynamic(() => import("./RemoteControlView"), {
	ssr: false,
});

// The item playing on this device, handed to the chosen device at its current position.
export interface PlayOnItem {
	mediaType: SessionMediaType;
	mediaId: number;
	getPosition: () => number;
	audioIndex: number | null;
	subtitleIndex: number | null;
}

export interface PlayOnButtonProps {
	className: string;
	iconClassName?: string;
	// Where the menu opens, relative to the window.
	menuStyle: CSSProperties;
	item?: PlayOnItem | null;
	videoRef?: RefObject<HTMLVideoElement | null>;
	// Pauses playback here once another device took over.
	onHandoff?: () => void;
	// Opens the menu from elsewhere, such as the player's Watch elsewhere menu. With these
	// set the menu follows open and the button itself is left out.
	open?: boolean;
	onOpenChange?: (open: boolean) => void;
}

function noActiveCast() {
	return null;
}

// "Play on" button with its menu and the remote control view it opens. In the player it
// moves the current item to another device, a Chromecast or AirPlay. In Watch mode it lists
// the account's devices and opens the remote for one of them.
export default function PlayOnButton({
	className,
	iconClassName = "w-5 h-5",
	menuStyle,
	item = null,
	videoRef,
	onHandoff,
	open,
	onOpenChange,
}: PlayOnButtonProps) {
	const remote = useRemotePresence();
	const [ownMenuOpen, setOwnMenuOpen] = useState(false);
	const controlled = open !== undefined;
	const menuOpen = controlled ? open : ownMenuOpen;
	const setMenuOpen = (next: boolean) => {
		if (onOpenChange) onOpenChange(next);
		if (!controlled) setOwnMenuOpen(next);
	};
	const [controller, setController] = useState<RemoteController | null>(null);
	const [castAvailable, setCastAvailable] = useState<boolean | null>(null);
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const { devices, loading } = useRemoteDevices(menuOpen);
	const airPlayAvailable = useAirPlayAvailable(videoRef);
	const activeCast = useSyncExternalStore(
		subscribeActiveCast,
		getActiveCast,
		noActiveCast,
	);
	const handsOff = item !== null;
	// Read from the page address while the menu is open, which only happens in the browser.
	const castNote: CastAddressNote | null =
		menuOpen && handsOff
			? castAddressNote(new URL(window.location.href))
			: null;

	// The Cast SDK is fetched from Google only once the menu opens.
	useEffect(() => {
		if (!menuOpen || !handsOff) return;
		let active = true;
		loadCastSdk().then(
			(available) => {
				if (active) setCastAvailable(available);
			},
			() => {
				if (active) setCastAvailable(false);
			},
		);
		return () => {
			active = false;
		};
	}, [menuOpen, handsOff]);

	const openMenu = () => {
		setError(null);
		setMenuOpen(true);
	};
	const closeMenu = () => {
		setError(null);
		setMenuOpen(false);
	};

	const pickDevice = async (device: RemoteDevice) => {
		if (!remote) return;
		setError(null);
		if (item) {
			setBusy(true);
			const { presence } = remote;
			const sent = await withCleanup(
				async () => {
					try {
						await sendRemoteCommand(device.deviceId, {
							command: "load",
							mediaType: item.mediaType,
							mediaId: item.mediaId,
							position: Math.max(0, item.getPosition()),
							fromDeviceId: presence.deviceId,
						});
						return true;
					} catch (failure) {
						setError(describeRemoteError(failure));
						return false;
					}
				},
				() => setBusy(false),
			);
			if (!sent) return;
			onHandoff?.();
		}
		setMenuOpen(false);
		setController(createDeviceController(remote.presence, device));
	};

	const cast = async () => {
		if (!item) return;
		setError(null);
		setBusy(true);
		await withCleanup(
			async () => {
				try {
					const started = await startCasting({
						mediaType: item.mediaType,
						mediaId: item.mediaId,
						position: Math.max(0, item.getPosition()),
						audioIndex: item.audioIndex,
						subtitleIndex: item.subtitleIndex,
					});
					onHandoff?.();
					setMenuOpen(false);
					setController(started);
				} catch (failure) {
					if (failure instanceof CastError && failure.cancelled)
						return;
					setError(
						failure instanceof Error
							? failure.message
							: "Casting could not start.",
					);
				}
			},
			() => {
				setBusy(false);
			},
		);
	};

	const airPlay = () => {
		setMenuOpen(false);
		showAirPlayPicker(videoRef?.current ?? null);
	};

	const portal = (content: ReactNode) =>
		typeof document !== "undefined"
			? createPortal(content, document.body)
			: null;

	return (
		<>
			{!controlled && (
				<button
					type="button"
					onClick={openMenu}
					className={className}
					aria-label="Play on another device"
					aria-haspopup="dialog"
					aria-expanded={menuOpen}
					title="Play on another device"
				>
					<Cast
						className={`${iconClassName} ${activeCast ? "text-primary" : ""}`}
					/>
				</button>
			)}
			{menuOpen &&
				portal(
					<PlayOnMenu
						devices={devices}
						loading={loading}
						handsOff={handsOff}
						castAvailable={castAvailable}
						castNote={castNote}
						castingTo={activeCast?.name ?? null}
						airPlayAvailable={airPlayAvailable}
						busy={busy}
						error={error}
						style={menuStyle}
						onPickDevice={(device) => void pickDevice(device)}
						onCast={() => void cast()}
						onOpenCast={() => {
							setMenuOpen(false);
							if (activeCast) setController(activeCast);
						}}
						onAirPlay={airPlay}
						onClose={closeMenu}
					/>,
				)}
			{controller &&
				portal(
					<RemoteControlView
						key={controller.key}
						controller={controller}
						onClose={() => setController(null)}
					/>,
				)}
		</>
	);
}
