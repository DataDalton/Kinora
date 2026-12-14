import type { RepeatMode } from "../api/playerSettings";

// Queue order for the music player's repeat and shuffle, and the volume curve of a crossfade.

// The track after the given one, or null at the end of a queue that does not repeat. Repeat
// one has no next track, since the same one plays again.
export function nextIndexOf(
	index: number,
	length: number,
	repeat: RepeatMode,
): number | null {
	if (length === 0 || repeat === "one") return null;
	if (index + 1 < length) return index + 1;
	return repeat === "all" ? 0 : null;
}

function shuffled<T>(items: T[], random: () => number): T[] {
	const copy = [...items];
	for (let last = copy.length - 1; last > 0; last--) {
		const pick = Math.floor(random() * (last + 1));
		[copy[last], copy[pick]] = [copy[pick], copy[last]];
	}
	return copy;
}

// A new queue in shuffled order that starts with the chosen track.
export function shuffleFrom<T>(
	tracks: T[],
	start: number,
	random: () => number = Math.random,
): T[] {
	if (tracks.length === 0) return [];
	const first = Math.min(Math.max(start, 0), tracks.length - 1);
	const rest = tracks.filter((_, position) => position !== first);
	return [tracks[first], ...shuffled(rest, random)];
}

// The queue with the tracks after the playing one shuffled. The playing track and the ones
// before it keep their place, so playback goes on undisturbed.
export function shuffleAfter<T>(
	queue: T[],
	index: number,
	random: () => number = Math.random,
): T[] {
	return [
		...queue.slice(0, index + 1),
		...shuffled(queue.slice(index + 1), random),
	];
}

// The queue with the tracks after the playing one back in their original order, leaving out
// those already played. The playing track keeps its place.
export function restoreOrder<T extends { id: number }>(
	queue: T[],
	index: number,
	original: T[],
): T[] {
	const played = queue.slice(0, index + 1);
	const left = new Map<number, number>();
	for (const track of played)
		left.set(track.id, (left.get(track.id) ?? 0) + 1);
	const rest = original.filter((track) => {
		const count = left.get(track.id) ?? 0;
		if (count === 0) return true;
		left.set(track.id, count - 1);
		return false;
	});
	return [...played, ...rest];
}

// Equal power volumes of a crossfade at a share of its length from 0 to 1, so the sum of
// both tracks keeps the same loudness.
export function crossfadeGains(progress: number): {
	incoming: number;
	outgoing: number;
} {
	const share = Math.min(Math.max(progress, 0), 1);
	return {
		incoming: Math.sin((share * Math.PI) / 2),
		outgoing: Math.cos((share * Math.PI) / 2),
	};
}
