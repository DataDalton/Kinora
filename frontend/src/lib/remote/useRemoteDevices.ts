"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { listRemoteDevices } from "./api";
import { useRemotePresence } from "./RemotePresenceContext";
import type { RemoteDevice } from "./types";

// The account's other devices, kept current from the realtime socket while enabled.
export function useRemoteDevices(enabled: boolean = true): {
	devices: RemoteDevice[];
	loading: boolean;
	refresh: () => void;
} {
	const remote = useRemotePresence();
	const presence = remote?.presence ?? null;
	const [devices, setDevices] = useState<RemoteDevice[]>([]);
	const [version, setVersion] = useState(0);
	// Each fetch is identified by the inputs it ran for. The list is loading until the fetch
	// for the current inputs settles.
	const request = useMemo(
		() => ({ presence, enabled, version }),
		[presence, enabled, version],
	);
	const [settledRequest, setSettledRequest] = useState<typeof request | null>(
		null,
	);
	const loading = Boolean(presence && enabled) && settledRequest !== request;

	const refresh = useCallback(() => setVersion((value) => value + 1), []);

	useEffect(() => {
		if (!request.presence || !request.enabled) return;
		const currentPresence = request.presence;
		let active = true;
		listRemoteDevices()
			.then((listed) => {
				if (active)
					setDevices(
						listed.filter(
							(device) =>
								device.deviceId !== currentPresence.deviceId,
						),
					);
			})
			.catch(() => {})
			.finally(() => {
				if (active) setSettledRequest(request);
			});
		return () => {
			active = false;
		};
	}, [request]);

	useEffect(() => {
		if (!presence || !enabled) return;
		return presence.listen((message) => {
			if (message.type === "remote_devices_changed") {
				refresh();
			} else if (message.type === "remote_device_state") {
				const update = message.device as RemoteDevice | undefined;
				if (!update || update.deviceId === presence.deviceId) return;
				setDevices((current) =>
					current.some(
						(device) => device.deviceId === update.deviceId,
					)
						? current.map((device) =>
								device.deviceId === update.deviceId
									? update
									: device,
							)
						: [update, ...current],
				);
			}
		});
	}, [presence, enabled, refresh]);

	return { devices: presence && enabled ? devices : [], loading, refresh };
}
