"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Tags, X } from "lucide-react";
import { api } from "@/lib/api";
import { replaceAddressSearch, useAddressSearch } from "@/lib/useAddressSearch";
import SelectDropdown from "@/components/SelectDropdown";
import {
	genresFromSearch,
	searchWithGenres,
	type GenreLibrary,
} from "@/lib/genres";

interface LibraryGenre {
	name: string;
	count: number;
}

const BUTTON_CLASS =
	"w-48 flex items-center justify-between gap-2 px-4 py-2 rounded-lg bg-card text-foreground hover:bg-accent font-medium text-sm text-left cursor-pointer transition";

// The genres chosen on a list page, kept in the page address so a genre link from a detail
// page opens the list filtered and the filter survives a reload. onChange runs after every
// change made here, so the page can return to its first page.
export function useGenreFilter(onChange?: () => void) {
	// The address reads as empty until hydration ends, so the prerendered page and the first
	// render agree.
	const search = useAddressSearch();
	const genres = useMemo(() => genresFromSearch(search), [search]);

	const changeGenres = (next: string[]) => {
		onChange?.();
		replaceAddressSearch(searchWithGenres(window.location.search, next));
	};

	return [genres, changeGenres] as const;
}

interface GenreFilterProps {
	library: GenreLibrary;
	selected: string[];
	onChange: (genres: string[]) => void;
}

// A genre dropdown for a library list. Each choice adds a genre, every chosen genre must
// match, and each one shows as a chip that removes it.
export default function GenreFilter({
	library,
	selected,
	onChange,
}: GenreFilterProps) {
	const { data } = useQuery({
		queryKey: ["libraryGenres", library],
		queryFn: async () => {
			const response = await api.get(`/${library}/genres`);
			return (response.data?.genres ?? []) as LibraryGenre[];
		},
		staleTime: 5 * 60 * 1000,
	});

	const chosen = new Set(selected.map((genre) => genre.toLowerCase()));
	const options = (Array.isArray(data) ? data : [])
		.filter((genre) => !chosen.has(genre.name.toLowerCase()))
		.map((genre) => ({
			value: genre.name,
			label: genre.name,
			description: `${genre.count} ${genre.count === 1 ? "item" : "items"}`,
		}));

	return (
		<div className="flex gap-2 flex-wrap items-center">
			<SelectDropdown<string>
				value=""
				options={options}
				onChange={(genre) => onChange([...selected, genre])}
				placeholder={selected.length > 0 ? "Add genre" : "Genre"}
				ariaLabel="Filter by genre"
				className={BUTTON_CLASS}
				menuWidth={240}
				disabled={options.length === 0}
			/>
			{selected.map((genre) => (
				<span
					key={genre}
					className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-accent text-accent-foreground font-medium"
				>
					<Tags className="w-3 h-3" />
					{genre}
					<button
						type="button"
						onClick={() =>
							onChange(selected.filter((name) => name !== genre))
						}
						aria-label={`Remove ${genre}`}
						className="p-0.5 rounded hover:text-foreground cursor-pointer"
					>
						<X className="w-3 h-3" />
					</button>
				</span>
			))}
		</div>
	);
}
