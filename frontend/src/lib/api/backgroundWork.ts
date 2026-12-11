// What the background work governor allows now, as the settings pages show it. The server
// decides how many analysis, thumbnail and prepared copy jobs run at once from live playback
// and CPU load.
export interface BackgroundWorkState {
	// One plain line such as "Running 3 at once, server idle".
	summary: string;
	paused: boolean;
	slots: number;
	running: number;
	watching: number;
}
