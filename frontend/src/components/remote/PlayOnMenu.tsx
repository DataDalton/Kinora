"use client";

import type { CSSProperties } from "react";
import { Airplay, Cast, Loader2, MonitorUp } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { CastAddressNote } from "@/lib/remote/cast";
import type { RemoteDevice } from "@/lib/remote/types";
import { KindIcon } from "./KindIcon";

const ITEM_CLASS =
	"w-full flex items-center gap-3 px-3 py-2 rounded-lg hover:bg-accent transition text-left cursor-pointer disabled:opacity-50";

// What a device is doing, in a few words.
export function deviceStatus(device: RemoteDevice): string {
	const state = device.state;
	if (!state?.playing || !state.title) return "Ready to play";
	return state.paused ? `Paused, ${state.title}` : `Playing ${state.title}`;
}

export interface PlayOnMenuProps {
	devices: RemoteDevice[];
	loading: boolean;
	// Whether choosing a device sends it what plays here, or only opens its remote.
	handsOff: boolean;
	// null while the Cast SDK is loading, false where casting is unavailable.
	castAvailable: boolean | null;
	castNote: CastAddressNote | null;
	castingTo: string | null;
	airPlayAvailable: boolean;
	busy: boolean;
	error: string | null;
	style: CSSProperties;
	onPickDevice: (device: RemoteDevice) => void;
	onCast: () => void;
	onOpenCast: () => void;
	onAirPlay: () => void;
	onClose: () => void;
}

// The list behind the Play on button: the account's other devices, Chromecast and AirPlay.
export default function PlayOnMenu({
	devices,
	loading,
	handsOff,
	castAvailable,
	castNote,
	castingTo,
	airPlayAvailable,
	busy,
	error,
	style,
	onPickDevice,
	onCast,
	onOpenCast,
	onAirPlay,
	onClose,
}: PlayOnMenuProps) {
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });

	return (
		<div
			className="fixed inset-0 z-[70]"
			{...backdrop}
			onKeyDown={(event) => {
				// Keys stay in the menu instead of reaching the player's shortcuts.
				if (event.key !== "Escape") event.stopPropagation();
			}}
		>
			<div
				role="dialog"
				aria-label="Play on"
				className="absolute w-80 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-2"
				style={style}
			>
				<p className="px-3 py-2 text-xs font-medium text-muted-foreground uppercase tracking-wider">
					Play on
				</p>
				{devices.map((device) => {
					return (
						<button
							key={device.deviceId}
							type="button"
							className={ITEM_CLASS}
							onClick={() => onPickDevice(device)}
							disabled={busy}
						>
							<KindIcon
								kind={device.kind}
								className="w-5 h-5 shrink-0"
							/>
							<span className="flex-1 min-w-0">
								<span className="block font-medium truncate">
									{device.name}
								</span>
								<span className="block text-xs text-muted-foreground truncate">
									{deviceStatus(device)}
								</span>
							</span>
						</button>
					);
				})}
				{devices.length === 0 && (
					<p className="px-3 py-2 text-sm text-muted-foreground">
						{loading ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							"No other devices have Kinora open. Open a video or Watch mode on another device to see it here."
						)}
					</p>
				)}
				{castingTo && (
					<button
						type="button"
						className={ITEM_CLASS}
						onClick={onOpenCast}
					>
						<Cast className="w-5 h-5 shrink-0 text-primary" />
						<span className="flex-1 min-w-0">
							<span className="block font-medium truncate">
								{castingTo}
							</span>
							<span className="block text-xs text-muted-foreground">
								Casting now, open the remote
							</span>
						</span>
					</button>
				)}
				{handsOff && castAvailable === null && (
					<p className="flex items-center gap-2 px-3 py-2 text-sm text-muted-foreground">
						<Loader2 className="w-4 h-4 animate-spin" />
						Looking for Chromecast support
					</p>
				)}
				{handsOff && castAvailable === true && (
					<button
						type="button"
						className={ITEM_CLASS}
						onClick={onCast}
						disabled={busy || castNote?.blocking === true}
					>
						<Cast className="w-5 h-5 shrink-0" />
						<span className="flex-1 font-medium">Chromecast</span>
					</button>
				)}
				{handsOff && castAvailable === true && castNote && (
					<p className="px-3 py-2 text-xs text-muted-foreground">
						{castNote.message}
					</p>
				)}
				{handsOff && airPlayAvailable && (
					<button
						type="button"
						className={ITEM_CLASS}
						onClick={onAirPlay}
						disabled={busy}
					>
						<Airplay className="w-5 h-5 shrink-0" />
						<span className="flex-1 font-medium">AirPlay</span>
					</button>
				)}
				{busy && (
					<p className="flex items-center gap-2 px-3 py-2 text-sm text-muted-foreground">
						<MonitorUp className="w-4 h-4" />
						Starting playback
					</p>
				)}
				{error && (
					<p
						role="alert"
						className="px-3 py-2 text-sm text-destructive"
					>
						{error}
					</p>
				)}
			</div>
		</div>
	);
}
