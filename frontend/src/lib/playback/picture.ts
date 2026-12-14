import type { AspectMode, PictureSettings } from "../api/playerSettings";

// Picture adjustments of the video player, done with CSS on the video element so they cost
// nothing on the server and apply at once.

// The CSS filter for brightness, contrast and saturation, or undefined at the defaults.
export function pictureFilter(picture: PictureSettings): string | undefined {
	const parts: string[] = [];
	if (picture.brightness !== 0)
		parts.push(`brightness(${round(1 + picture.brightness / 100)})`);
	if (picture.contrast !== 0)
		parts.push(`contrast(${round(1 + picture.contrast / 100)})`);
	if (picture.saturation !== 0)
		parts.push(`saturate(${round(1 + picture.saturation / 100)})`);
	return parts.length > 0 ? parts.join(" ") : undefined;
}

function round(value: number): number {
	return Math.round(value * 1000) / 1000;
}

// Zoom enlarges the fitted picture by this factor, which takes away the black bars of a wide
// film stored inside a 16:9 frame.
export const ZOOM_FACTOR = 4 / 3;

const FORCED_RATIOS: Partial<Record<AspectMode, number>> = {
	"4:3": 4 / 3,
	"16:9": 16 / 9,
	"21:9": 21 / 9,
};

export interface AspectStyle {
	objectFit: "contain" | "cover" | "fill";
	// Size and place of the element inside the player in pixels, when it is not the whole area.
	box: { left: number; top: number; width: number; height: number } | null;
	transform: string | undefined;
}

// How the video element is sized for an aspect mode in a player of the given size. Fit shows
// the whole picture, fill crops it to cover the player, zoom enlarges the fitted picture,
// stretch fills the player out of shape, and the ratios show the picture at that shape.
export function aspectStyle(
	aspect: AspectMode,
	playerWidth: number,
	playerHeight: number,
): AspectStyle {
	switch (aspect) {
		case "fill":
			return { objectFit: "cover", box: null, transform: undefined };
		case "zoom":
			return {
				objectFit: "contain",
				box: null,
				transform: `scale(${round(ZOOM_FACTOR)})`,
			};
		case "stretch":
			return { objectFit: "fill", box: null, transform: undefined };
		case "fit":
			return { objectFit: "contain", box: null, transform: undefined };
		default: {
			const ratio = FORCED_RATIOS[aspect];
			if (!ratio || playerWidth <= 0 || playerHeight <= 0)
				return {
					objectFit: "contain",
					box: null,
					transform: undefined,
				};
			const wide = playerWidth / playerHeight > ratio;
			const width = wide ? playerHeight * ratio : playerWidth;
			const height = wide ? playerHeight : playerWidth / ratio;
			return {
				objectFit: "fill",
				box: {
					left: (playerWidth - width) / 2,
					top: (playerHeight - height) / 2,
					width,
					height,
				},
				transform: undefined,
			};
		}
	}
}

export const ASPECT_LABELS: Record<AspectMode, string> = {
	fit: "Fit",
	fill: "Fill",
	zoom: "Zoom",
	stretch: "Stretch",
	"4:3": "4:3",
	"16:9": "16:9",
	"21:9": "21:9",
};
