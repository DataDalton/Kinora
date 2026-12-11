import axios from "axios";
import api from "../api";
import type { RemoteCommand, RemoteDevice } from "./types";

export async function listRemoteDevices(): Promise<RemoteDevice[]> {
	const response = await api.get("/remote/devices");
	return Array.isArray(response.data) ? response.data : [];
}

export async function sendRemoteCommand(
	deviceId: string,
	command: RemoteCommand,
): Promise<void> {
	await api.post(
		`/remote/devices/${encodeURIComponent(deviceId)}/command`,
		command,
	);
}

// A plain message for a command the server refused.
export function describeRemoteError(error: unknown): string {
	if (axios.isAxiosError(error)) {
		const status = error.response?.status;
		if (status === 404) return "That device closed Kinora or went offline.";
		if (status === 429)
			return "Too many commands in a short time. Wait a moment and try again.";
		if (status === 403) return "Your account is not allowed to play this.";
		if (!error.response)
			return "The server could not be reached. Check the connection and try again.";
	}
	return "The command could not be sent.";
}
