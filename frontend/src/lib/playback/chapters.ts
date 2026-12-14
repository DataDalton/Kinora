import type { PlaybackChapter } from "../api/playback";

const NUMBERED_CHAPTER =
	/^(chapter|chapitre|kapitel|cap[ií]tulo|capitolo)?\s*\d+$/i;

// Whether any chapter carries a name of its own. Files often number their chapters only,
// and a list of those says nothing the marks on the seek bar do not.
export function hasNamedChapters(chapters: PlaybackChapter[]): boolean {
	return chapters.some((chapter) => {
		const title = chapter.title?.trim();
		return !!title && !NUMBERED_CHAPTER.test(title);
	});
}
