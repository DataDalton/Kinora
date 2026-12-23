"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search } from "lucide-react";
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import { posterUrl } from "@/lib/posterUrl";
import {
	MIN_QUERY_LENGTH,
	searchLibrary,
	type LibraryMatch,
} from "@/lib/api/librarySearch";
import {
	mediaItemPath,
	mediaTypeIcon,
	mediaTypeOf,
	mediaTypesQuery,
	useMediaTypes,
	type MediaTypeCatalog,
} from "@/lib/mediaTypes";

const RESULT_LIMIT = 8;

interface QuickSearchProps {
	// Opens the results as a list under the box, or fills the dialog it sits in.
	variant?: "dropdown" | "dialog";
	autoFocus?: boolean;
	// Runs when a result is opened, so a dialog around the search can close.
	onOpenResult?: () => void;
}

// Finds titles in the library as they are typed. The arrow keys move through the results,
// Enter opens one, and the last entry looks for the text outside the library.
export default function QuickSearch({
	variant = "dropdown",
	autoFocus = false,
	onOpenResult,
}: QuickSearchProps) {
	const router = useRouter();
	const queryClient = useQueryClient();
	const listId = useId();
	const boxRef = useRef<HTMLDivElement>(null);
	const inputRef = useRef<HTMLInputElement>(null);
	const listRef = useRef<HTMLDivElement>(null);
	const [isOpen, setIsOpen] = useState(false);
	const [activeIndex, setActiveIndex] = useState(0);
	const { searchText, searchTerm, changeSearchText } = useDebouncedSearch(
		() => setActiveIndex(0),
	);
	// The pages of the results come from the media types, wanted once the search is in use.
	const {
		data: catalog,
		isError: isCatalogError,
		error: catalogError,
	} = useMediaTypes(variant === "dialog" || isOpen);

	const typed = searchText.trim();
	const matchesOf = (term: string) => ({
		queryKey: ["library-search", term],
		queryFn: ({ signal }: { signal?: AbortSignal }) =>
			searchLibrary(term, RESULT_LIMIT, signal),
		// Titles are added and removed all the time, so an old answer is not reused for long.
		staleTime: 30_000,
	});
	const {
		data,
		isError: isSearchError,
		error: searchError,
	} = useQuery({
		...matchesOf(searchTerm),
		enabled: searchTerm.length >= MIN_QUERY_LENGTH,
	});
	const canSearch = typed.length >= MIN_QUERY_LENGTH;
	// Results of the text in the box. While newer text waits for its answer there are none,
	// so Enter never opens a result of older text.
	const matches = typed === searchTerm && catalog ? data : undefined;
	const isError = (isSearchError && typed === searchTerm) || isCatalogError;
	const isListed = canSearch && (variant === "dialog" || isOpen);

	const hrefOf = (
		match: LibraryMatch,
		types: MediaTypeCatalog | undefined = catalog,
	) => mediaItemPath(types, match.media_type, match.id) ?? "/";
	const addHref = `/search?q=${encodeURIComponent(typed)}`;
	// The entry after the last result searches for the text outside the library.
	const lastIndex = matches?.length ?? 0;
	const selectedIndex = Math.min(activeIndex, lastIndex);
	const optionId = (index: number) => `${listId}-${index}`;

	const close = () => {
		setIsOpen(false);
		changeSearchText("");
		onOpenResult?.();
	};
	const openPage = (href: string) => {
		router.push(href);
		close();
	};

	useEffect(() => {
		if (variant !== "dropdown") return;
		const onPress = (event: MouseEvent) => {
			if (!boxRef.current?.contains(event.target as Node))
				setIsOpen(false);
		};
		document.addEventListener("mousedown", onPress);
		return () => document.removeEventListener("mousedown", onPress);
	}, [variant]);

	useEffect(() => {
		if (autoFocus) inputRef.current?.focus();
	}, [autoFocus]);

	const moveTo = (index: number) => {
		setActiveIndex(index);
		listRef.current
			?.querySelector(`[data-index="${index}"]`)
			?.scrollIntoView({ block: "nearest" });
	};

	const openSelected = async () => {
		if (matches) {
			openPage(
				selectedIndex < matches.length
					? hrefOf(matches[selectedIndex])
					: addHref,
			);
			return;
		}
		// Enter pressed before the answer arrived opens the best match once it is known.
		try {
			const [[best], types] = await Promise.all([
				queryClient.fetchQuery(matchesOf(typed)),
				queryClient.fetchQuery(mediaTypesQuery),
			]);
			openPage(best ? hrefOf(best, types) : addHref);
		} catch {
			// The list shows the failed search.
		}
	};

	const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
		if (event.nativeEvent.isComposing) return;
		if (event.key === "Escape") {
			// The dialog closes itself on Escape.
			if (variant === "dialog" || !isListed) return;
			event.preventDefault();
			setIsOpen(false);
			return;
		}
		if (!canSearch) return;
		if (event.key === "ArrowDown" || event.key === "ArrowUp") {
			event.preventDefault();
			setIsOpen(true);
			const step = event.key === "ArrowDown" ? 1 : lastIndex;
			moveTo((selectedIndex + step) % (lastIndex + 1));
		} else if (event.key === "Enter") {
			event.preventDefault();
			void openSelected();
		}
	};

	const optionClass = (index: number) =>
		`rounded-lg transition ${index === selectedIndex ? "bg-accent" : "hover:bg-accent"}`;

	return (
		<div className="relative" ref={boxRef}>
			<div className="relative">
				<Search className="w-5 h-5 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
				<input
					ref={inputRef}
					type="text"
					role="combobox"
					aria-label="Search your library"
					aria-expanded={isListed}
					aria-controls={listId}
					aria-autocomplete="list"
					aria-activedescendant={
						isListed && matches
							? optionId(selectedIndex)
							: undefined
					}
					autoComplete="off"
					value={searchText}
					onChange={(event) => {
						changeSearchText(event.target.value);
						setIsOpen(true);
					}}
					onFocus={() => setIsOpen(true)}
					onKeyDown={onKeyDown}
					placeholder="Quick Search..."
					className="w-full pl-10 pr-4 py-3 rounded-lg bg-accent/50 border border-border hover:bg-accent hover:border-primary/30 focus:bg-accent focus:border-primary/30 focus:outline-none transition-all text-sm placeholder:text-muted-foreground"
				/>
			</div>

			{isListed && (
				<div
					ref={listRef}
					id={listId}
					role="listbox"
					aria-label="Search results"
					className={
						variant === "dropdown"
							? "absolute top-full left-0 right-0 mt-2 bg-background border border-border rounded-lg shadow-2xl z-50 max-h-96 overflow-y-auto"
							: "mt-2 max-h-96 overflow-y-auto"
					}
				>
					{!matches ? (
						<p className="p-4 text-center text-sm text-muted-foreground">
							{isError
								? apiErrorMessage(
										searchError ?? catalogError,
										"The search didn't work. Try again.",
									)
								: "Searching..."}
						</p>
					) : (
						<>
							{matches.length === 0 && (
								<p className="p-4 text-sm text-muted-foreground text-center">
									No items found in library
								</p>
							)}
							{matches.length > 0 && (
								<div className="p-2">
									{matches.map((match, index) => (
										<Link
											key={`${match.media_type}-${match.id}`}
											id={optionId(index)}
											data-index={index}
											role="option"
											aria-selected={
												index === selectedIndex
											}
											tabIndex={-1}
											href={hrefOf(match)}
											onClick={close}
											className={`flex items-center gap-3 p-2 ${optionClass(index)}`}
										>
											<MatchImage match={match} />
											<div className="flex-1 min-w-0">
												<p className="font-medium text-sm truncate">
													{match.title}
												</p>
												<p className="text-xs text-muted-foreground truncate">
													{mediaTypeOf(
														catalog,
														match.media_type,
													)?.label ??
														match.media_type}
													{match.detail &&
														` · ${match.detail}`}
												</p>
											</div>
										</Link>
									))}
								</div>
							)}
							<div className="border-t border-border p-2">
								<Link
									id={optionId(lastIndex)}
									data-index={lastIndex}
									role="option"
									aria-selected={selectedIndex === lastIndex}
									tabIndex={-1}
									href={addHref}
									onClick={close}
									className={`flex items-center justify-center gap-2 p-2 text-sm text-primary ${optionClass(lastIndex)}`}
								>
									<Plus className="w-4 h-4 shrink-0" />
									<span className="truncate">
										{matches.length > 0
											? "Add new media"
											: `Search for "${typed}" to add`}
									</span>
								</Link>
							</div>
						</>
					)}
				</div>
			)}
		</div>
	);
}

// The poster or cover of a result, or the icon of its type when it has none.
function MatchImage({ match }: { match: LibraryMatch }) {
	const url = posterUrl(match.poster_path, "w92");
	const isSquare =
		match.media_type === "artist" || match.media_type === "album";
	const size = `w-10 ${isSquare ? "h-10" : "h-14"} rounded shrink-0`;
	if (url)
		return (
			<Image
				src={url}
				alt=""
				className={`object-cover ${size}`}
				width={40}
				height={isSquare ? 40 : 56}
			/>
		);
	const Icon = mediaTypeIcon(match.media_type);
	return (
		<span className={`flex items-center justify-center bg-muted ${size}`}>
			<Icon className="w-5 h-5 text-muted-foreground" />
		</span>
	);
}

// The quick search in a dialog, for places too narrow to hold the box itself.
export function QuickSearchDialog({ onClose }: { onClose: () => void }) {
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
	});
	return (
		<div
			role="dialog"
			aria-modal="true"
			aria-label="Search your library"
			className="fixed inset-0 z-[70] flex items-start justify-center p-4 bg-black/60 backdrop-blur-sm"
			style={{ paddingTop: "calc(var(--safe-top) + 4rem)" }}
			{...backdropProps}
		>
			<div className="bg-background rounded-xl border border-border shadow-2xl w-full max-w-md p-4">
				<QuickSearch
					variant="dialog"
					autoFocus
					onOpenResult={onClose}
				/>
			</div>
		</div>
	);
}
