"use client";

import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch";
import {
	MIN_QUERY_LENGTH,
	searchLibrary,
	type LibraryMatch,
} from "@/lib/api/librarySearch";
import { mediaTypeOf, useMediaTypes } from "@/lib/mediaTypes";

const RESULT_LIMIT = 20;
const SHOWN_RESULTS = 6;

interface TitlePickerProps {
	id: string;
	selected: LibraryMatch | null;
	onSelect: (match: LibraryMatch | null) => void;
}

// Picks the library title a torrent belongs to. An artist is left out, since a download
// belongs to one album.
export default function TitlePicker({
	id,
	selected,
	onSelect,
}: TitlePickerProps) {
	const { searchText, searchTerm, changeSearchText } = useDebouncedSearch(
		() => {},
	);
	const { data: catalog } = useMediaTypes();
	const canSearch = searchTerm.length >= MIN_QUERY_LENGTH;
	const { data, isError } = useQuery({
		queryKey: ["library-search", "titles", searchTerm],
		queryFn: ({ signal }) =>
			searchLibrary(searchTerm, RESULT_LIMIT, signal),
		enabled: canSearch && !selected,
		staleTime: 30_000,
	});
	const matches = data
		?.filter((match) => match.media_type !== "artist")
		.slice(0, SHOWN_RESULTS);

	const describe = (match: LibraryMatch) =>
		[mediaTypeOf(catalog, match.media_type)?.label, match.detail]
			.filter(Boolean)
			.join(" · ");

	if (selected)
		return (
			<div className="flex items-center gap-3 px-3 py-2 rounded-lg bg-background border border-border text-sm">
				<div className="flex-1 min-w-0">
					<div className="truncate font-medium">{selected.title}</div>
					<div className="text-xs text-muted-foreground">
						{describe(selected)}
					</div>
				</div>
				<button
					type="button"
					onClick={() => onSelect(null)}
					aria-label="Choose another title"
					className="p-1 rounded hover:bg-accent cursor-pointer"
				>
					<X className="w-4 h-4" />
				</button>
			</div>
		);

	return (
		<div>
			<input
				id={id}
				type="text"
				value={searchText}
				onChange={(event) => changeSearchText(event.target.value)}
				placeholder="Search your library"
				autoComplete="off"
				className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
			/>
			{canSearch && isError && (
				<p className="mt-1 text-xs text-destructive">
					The search didn&apos;t work. Try again.
				</p>
			)}
			{canSearch && matches && (
				<ul className="mt-1 rounded-lg border border-border divide-y divide-border overflow-hidden">
					{matches.length === 0 && (
						<li className="px-3 py-2 text-xs text-muted-foreground">
							Nothing in your library matches
						</li>
					)}
					{matches.map((match) => (
						<li key={`${match.media_type}-${match.id}`}>
							<button
								type="button"
								onClick={() => onSelect(match)}
								className="w-full px-3 py-2 text-left text-sm hover:bg-accent transition cursor-pointer"
							>
								<span className="block truncate">
									{match.title}
								</span>
								<span className="block text-xs text-muted-foreground">
									{describe(match)}
								</span>
							</button>
						</li>
					))}
				</ul>
			)}
		</div>
	);
}
