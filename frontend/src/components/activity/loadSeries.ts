import type { LoadPoint } from "@/lib/playbackActivity";

// Series colours stepped for the dark card surface, in a fixed order so a series keeps its
// colour whichever others are shown.
export const SERIES_COLORS = ["#338ced", "#e76624", "#00a888"];

// The height of each load chart, also kept by the placeholder shown while the chart's code
// loads.
export const LOAD_CHART_HEIGHT = 140;

export interface LoadSeries {
	key: keyof LoadPoint;
	label: string;
}
