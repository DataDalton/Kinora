// Ambient light of the video player. A small copy of the picture is read now and then, and the
// average colours along its four edges fill the space around the video, softened toward black.

export interface Rgb {
	r: number;
	g: number;
	b: number;
}

export interface EdgeColors {
	top: Rgb;
	bottom: Rgb;
	left: Rgb;
	right: Rgb;
}

// Width and height of the copy the colours are read from.
export const SAMPLE_WIDTH = 32;
export const SAMPLE_HEIGHT = 18;
// Milliseconds between two readings while the video plays.
export const SAMPLE_INTERVAL_MS = 750;
// Share of the sample width or height each edge band covers.
const BAND_SHARE = 0.2;
// Share of the colour kept, the rest goes toward black so the light stays soft.
const STRENGTH = 0.55;

function average(
	data: Uint8ClampedArray,
	width: number,
	x0: number,
	y0: number,
	x1: number,
	y1: number,
): Rgb {
	let r = 0;
	let g = 0;
	let b = 0;
	let count = 0;
	for (let y = y0; y < y1; y++) {
		for (let x = x0; x < x1; x++) {
			const index = (y * width + x) * 4;
			r += data[index];
			g += data[index + 1];
			b += data[index + 2];
			count++;
		}
	}
	if (count === 0) return { r: 0, g: 0, b: 0 };
	return {
		r: Math.round(r / count),
		g: Math.round(g / count),
		b: Math.round(b / count),
	};
}

// The average colour of a band along each edge of RGBA pixel data.
export function edgeColors(
	data: Uint8ClampedArray,
	width: number,
	height: number,
): EdgeColors {
	const bandX = Math.max(1, Math.round(width * BAND_SHARE));
	const bandY = Math.max(1, Math.round(height * BAND_SHARE));
	return {
		top: average(data, width, 0, 0, width, bandY),
		bottom: average(data, width, 0, height - bandY, width, height),
		left: average(data, width, 0, 0, bandX, height),
		right: average(data, width, width - bandX, 0, width, height),
	};
}

function soft(color: Rgb): string {
	const scale = (value: number) => Math.round(value * STRENGTH);
	return `rgb(${scale(color.r)}, ${scale(color.g)}, ${scale(color.b)})`;
}

// A CSS background that glows from each edge colour toward the middle.
export function ambientBackground(colors: EdgeColors): string {
	return [
		`linear-gradient(to bottom, ${soft(colors.top)}, transparent 45%)`,
		`linear-gradient(to top, ${soft(colors.bottom)}, transparent 45%)`,
		`linear-gradient(to right, ${soft(colors.left)}, transparent 45%)`,
		`linear-gradient(to left, ${soft(colors.right)}, transparent 45%)`,
		"#000",
	].join(", ");
}
