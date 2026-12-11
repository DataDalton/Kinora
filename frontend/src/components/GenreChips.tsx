import Link from "next/link";
import {
	genreListHref,
	genreNames,
	themeNames,
	type GenreLibrary,
	type StoredGenres,
} from "@/lib/genres";

interface GenreChipsProps {
	library: GenreLibrary;
	genres: StoredGenres;
	keywords?: unknown;
	// The music list view a genre link opens, albums for an album page.
	view?: "artists" | "albums";
	// Classes of each genre chip. The default is the detail page chip.
	chipClassName?: string;
}

const GENRE_CHIP_CLASS =
	"px-2 py-1 text-xs rounded bg-accent text-accent-foreground font-medium hover:bg-primary/20 transition";
const THEME_CHIP_CLASS =
	"px-1.5 py-0.5 text-xs rounded bg-muted text-muted-foreground";

// Genre chips that open the library list filtered by that genre, with the item's themes
// (keywords) as smaller chips below them.
export default function GenreChips({
	library,
	genres,
	keywords,
	view,
	chipClassName = GENRE_CHIP_CLASS,
}: GenreChipsProps) {
	const names = genreNames(genres);
	const themes = themeNames(keywords);
	if (names.length === 0 && themes.length === 0) return null;
	return (
		<div className="space-y-2">
			{names.length > 0 && (
				<div className="flex flex-wrap gap-2">
					{names.map((genre) => (
						<Link
							key={genre}
							href={genreListHref(library, genre, view)}
							className={chipClassName}
							title={`Show every ${genre} title in the library`}
						>
							{genre}
						</Link>
					))}
				</div>
			)}
			{themes.length > 0 && (
				<div className="flex flex-wrap gap-1" aria-label="Themes">
					{themes.map((theme) => (
						<span key={theme} className={THEME_CHIP_CLASS}>
							{theme}
						</span>
					))}
				</div>
			)}
		</div>
	);
}
