import type { QueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";

export const SETUP_STATUS_KEY = ["setup-status"];

export interface SetupStatus {
	// Everything setup asks for is in place.
	is_setup_complete: boolean;
	has_download_client: boolean;
	has_tmdb_key: boolean;
	has_root_folders: boolean;
	is_admin: boolean;
	// Setup was finished, which adds the default settings and media profile.
	is_finished: boolean;
}

export async function getSetupStatus(): Promise<SetupStatus> {
	return (await api.get("/setup/status")).data;
}

export async function finishSetup(): Promise<void> {
	await api.post("/setup/complete");
}

// Finishes setup when the change just made was the last one missing, the same way the
// setup wizard does. Returns whether it did.
export async function finishSetupIfReady(
	queryClient: QueryClient,
): Promise<boolean> {
	const status = await getSetupStatus();
	const isReady = status.is_setup_complete && !status.is_finished;
	if (isReady) {
		await finishSetup();
		queryClient.invalidateQueries({ queryKey: ["media-profiles"] });
		queryClient.invalidateQueries({ queryKey: ["settings"] });
	}
	queryClient.invalidateQueries({ queryKey: SETUP_STATUS_KEY });
	return isReady;
}
