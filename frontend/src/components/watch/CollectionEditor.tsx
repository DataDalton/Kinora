"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Library, Loader2, Plus, Search, X } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	createCollection,
	getAllCollectionItems,
	isDetailMediaType,
	previewCollectionRules,
	searchWatch,
	updateCollection,
	WATCH_QUERY_KEY,
	watchImageUrl,
	type CollectionInput,
	type CollectionKind,
	type CollectionSort,
	type DetailMediaType,
	type WatchCollection,
} from "@/lib/api/watch";
import {
	buildRules,
	DEFAULT_SORTS,
	dayOptions,
	draftFromCondition,
	isRuleKind,
	kindOptions,
	MONTH_OPTIONS,
	newCondition,
	seasonalDay,
	sortOptions,
	type DraftCondition,
} from "./collectionRules";
import RuleBuilder, { ruleDropdownClass, ruleFieldClass } from "./RuleBuilder";

// Wait after the last rule change before the preview asks the server again.
const PREVIEW_DELAY_MS = 400;
const SEARCH_DELAY_MS = 300;
// Search results listed at most.
const SEARCH_RESULTS = 12;

const MEDIA_LABELS: Record<DetailMediaType, string> = {
	movie: "Movie",
	show: "Show",
	anime: "Anime",
	album: "Album",
};

interface PickedItem {
	mediaType: DetailMediaType;
	id: number;
	title: string;
	year: number | null;
	posterPath: string | null;
}

function useDebounced<T>(value: T, delay: number): T {
	const [debounced, setDebounced] = useState(value);
	useEffect(() => {
		const timer = setTimeout(() => setDebounced(value), delay);
		return () => clearTimeout(timer);
	}, [value, delay]);
	return debounced;
}

function Thumb({ path, title }: { path: string | null; title: string }) {
	const image = watchImageUrl(path, "w185");
	return (
		<div
			className="relative bg-muted rounded-lg overflow-hidden flex-shrink-0"
			style={{ width: 48, aspectRatio: "2 / 3" }}
		>
			{image ? (
				// eslint-disable-next-line @next/next/no-img-element -- small poster in the editor
				<img
					src={image}
					alt={title}
					loading="lazy"
					className="absolute inset-0 w-full h-full object-cover"
				/>
			) : (
				<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
					<Library className="w-4 h-4" />
				</div>
			)}
		</div>
	);
}

function itemLabel(item: PickedItem): string {
	const year = item.year ? ` (${item.year})` : "";
	return `${item.title}${year}`;
}

// The picked items of a manual collection, with a library search to add more.
function ManualItems({
	items,
	loading,
	onChange,
}: {
	items: PickedItem[];
	loading: boolean;
	onChange: (items: PickedItem[]) => void;
}) {
	const [query, setQuery] = useState("");
	const search = useDebounced(query.trim(), SEARCH_DELAY_MS);
	const { data, isFetching } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "editorSearch", search],
		queryFn: () => searchWatch(search),
		enabled: search.length > 0,
		staleTime: 30_000,
	});
	const picked = new Set(items.map((item) => `${item.mediaType}:${item.id}`));
	const results: PickedItem[] = (data?.library ?? [])
		.filter((card) => isDetailMediaType(card.mediaType))
		.slice(0, SEARCH_RESULTS)
		.map((card) => ({
			mediaType: card.mediaType as DetailMediaType,
			id: card.id,
			title: card.title,
			year: card.year,
			posterPath: card.posterPath,
		}));

	return (
		<div className="space-y-4">
			<div>
				<p className="font-medium mb-2">
					{items.length === 1 ? "1 item" : `${items.length} items`}
				</p>
				{loading ? (
					<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
				) : items.length === 0 ? (
					<p className="text-sm text-muted-foreground">
						Search the library below to add items.
					</p>
				) : (
					<ul
						className="space-y-2"
						aria-label="Items in this collection"
					>
						{items.map((item) => (
							<li
								key={`${item.mediaType}:${item.id}`}
								className="flex items-center gap-3"
							>
								<Thumb path={item.posterPath} title="" />
								<div className="flex-1 min-w-0">
									<p className="truncate">
										{itemLabel(item)}
									</p>
									<p className="text-sm text-muted-foreground">
										{MEDIA_LABELS[item.mediaType]}
									</p>
								</div>
								<button
									type="button"
									onClick={() =>
										onChange(
											items.filter(
												(entry) =>
													entry.mediaType !==
														item.mediaType ||
													entry.id !== item.id,
											),
										)
									}
									aria-label={`Remove ${item.title}`}
									className="watch-focus p-2 rounded-lg text-destructive hover:bg-destructive/10 transition cursor-pointer"
								>
									<X className="w-5 h-5" />
								</button>
							</li>
						))}
					</ul>
				)}
			</div>
			<div className="space-y-2">
				<label
					className="font-medium block"
					htmlFor="collection-search"
				>
					Add from the library
				</label>
				<div className="relative">
					<Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
					<input
						id="collection-search"
						value={query}
						onChange={(event) => setQuery(event.target.value)}
						placeholder="Search movies, shows, anime and albums"
						className={`watch-focus ${ruleFieldClass}`}
						style={{ paddingLeft: 36 }}
					/>
				</div>
				{isFetching && (
					<Loader2 className="w-5 h-5 animate-spin text-muted-foreground" />
				)}
				{search && !isFetching && data && results.length === 0 && (
					<p className="text-sm text-muted-foreground">
						Nothing in the library matches.
					</p>
				)}
				{results.length > 0 && (
					<ul className="space-y-2" aria-label="Search results">
						{results.map((item) => {
							const already = picked.has(
								`${item.mediaType}:${item.id}`,
							);
							return (
								<li
									key={`${item.mediaType}:${item.id}`}
									className="flex items-center gap-3"
								>
									<Thumb path={item.posterPath} title="" />
									<div className="flex-1 min-w-0">
										<p className="truncate">
											{itemLabel(item)}
										</p>
										<p className="text-sm text-muted-foreground">
											{MEDIA_LABELS[item.mediaType]}
										</p>
									</div>
									<button
										type="button"
										onClick={() =>
											onChange([...items, item])
										}
										disabled={already}
										aria-label={`Add ${item.title}`}
										className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
									>
										<Plus className="w-4 h-4" />
										{already ? "Added" : "Add"}
									</button>
								</li>
							);
						})}
					</ul>
				)}
			</div>
		</div>
	);
}

// What the rules match right now, refreshed shortly after each change.
function RulePreviewPanel({
	match,
	conditions,
	sort,
}: {
	match: "all" | "any";
	conditions: DraftCondition[];
	sort: CollectionSort;
}) {
	const built = buildRules(match, conditions);
	const rules = "rules" in built ? built.rules : null;
	const key = useDebounced(
		rules ? JSON.stringify(rules) : "",
		PREVIEW_DELAY_MS,
	);
	const { data, isFetching, error } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "rulePreview", key, sort],
		queryFn: () => previewCollectionRules(JSON.parse(key), sort),
		enabled: key !== "",
		staleTime: 30_000,
		retry: false,
	});

	return (
		<section
			className="space-y-3 p-5 rounded-xl border border-border bg-card"
			aria-label="Matching items"
			aria-live="polite"
		>
			<div className="flex items-center gap-2">
				<p className="font-medium">Matching items</p>
				{isFetching && (
					<Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
				)}
			</div>
			{"error" in built ? (
				<p className="text-sm text-muted-foreground">{built.error}</p>
			) : error ? (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(error, "The preview could not be loaded.")}
				</p>
			) : data ? (
				<>
					<p className="text-sm text-muted-foreground">
						{data.count === 1
							? "1 item matches"
							: `${data.count} items match`}
					</p>
					{data.items.length > 0 && (
						<ul className="flex flex-wrap gap-3">
							{data.items.map((card) => (
								<li
									key={`${card.mediaType}:${card.id}`}
									style={{ width: 72 }}
								>
									<Thumb
										path={card.posterPath}
										title={card.title}
									/>
									<p className="text-xs truncate">
										{card.title}
									</p>
								</li>
							))}
						</ul>
					)}
				</>
			) : null}
		</section>
	);
}

function DayPicker({
	label,
	value,
	onChange,
}: {
	label: string;
	value: string;
	onChange: (value: string) => void;
}) {
	const [month, day] = value.split("-");
	return (
		<div className="space-y-2">
			<p className="font-medium">{label}</p>
			<div className="flex gap-2">
				<div style={{ width: 180 }}>
					<SelectDropdown
						value={month}
						options={MONTH_OPTIONS}
						onChange={(next) => onChange(seasonalDay(next, day))}
						ariaLabel={`${label} month`}
						className={ruleDropdownClass}
					/>
				</div>
				<div style={{ width: 100 }}>
					<SelectDropdown
						value={day}
						options={dayOptions(month)}
						onChange={(next) => onChange(seasonalDay(month, next))}
						ariaLabel={`${label} day`}
						className={ruleDropdownClass}
					/>
				</div>
			</div>
		</div>
	);
}

interface CollectionEditorProps {
	// The collection to change, or null to create a new one.
	collection: WatchCollection | null;
	onClose: () => void;
	onSaved?: (collection: WatchCollection, created: boolean) => void;
}

// Creates or changes a manual, smart or seasonal collection in a dialog.
export default function CollectionEditor({
	collection,
	onClose,
	onSaved,
}: CollectionEditorProps) {
	const queryClient = useQueryClient();
	const editing = collection !== null;
	const initialKind = (collection?.kind as CollectionKind) ?? "manual";
	const [name, setName] = useState(collection?.name ?? "");
	const [description, setDescription] = useState(
		collection?.description ?? "",
	);
	const [kind, setKind] = useState<CollectionKind>(initialKind);
	const [match, setMatch] = useState<"all" | "any">(
		collection?.rules?.match ?? "all",
	);
	const [conditions, setConditions] = useState<DraftCondition[]>(() =>
		collection?.rules?.conditions?.length
			? collection.rules.conditions.map(draftFromCondition)
			: [newCondition()],
	);
	const [seasonalStart, setSeasonalStart] = useState(
		collection?.seasonalStart ?? "12-01",
	);
	const [seasonalEnd, setSeasonalEnd] = useState(
		collection?.seasonalEnd ?? "12-31",
	);
	const [sort, setSort] = useState<CollectionSort>(
		collection?.sort ?? DEFAULT_SORTS[initialKind],
	);
	const [changedItems, setItems] = useState<PickedItem[]>([]);
	const [itemsChanged, setItemsChanged] = useState(false);
	const [error, setError] = useState<string | null>(null);

	const storedItems = useQuery({
		queryKey: [WATCH_QUERY_KEY, "editorItems", collection?.id],
		queryFn: () => getAllCollectionItems(collection!.id),
		enabled: editing && initialKind === "manual",
		staleTime: 0,
	});
	const storedPicked = useMemo(
		() =>
			storedItems.data
				?.filter((card) => isDetailMediaType(card.mediaType))
				.map(
					(card): PickedItem => ({
						mediaType: card.mediaType as DetailMediaType,
						id: card.id,
						title: card.title,
						year: card.year,
						posterPath: card.posterPath,
					}),
				),
		[storedItems.data],
	);
	// The stored items show until the first change made here.
	const items = itemsChanged ? changedItems : (storedPicked ?? changedItems);

	const save = useMutation({
		mutationFn: (input: CollectionInput) =>
			editing
				? updateCollection(collection.id, input)
				: createCollection(input),
		onSuccess: (saved) => {
			queryClient.invalidateQueries({ queryKey: [WATCH_QUERY_KEY] });
			onSaved?.(saved, !editing);
			onClose();
		},
		onError: (failure) =>
			setError(
				apiErrorMessage(failure, "The collection could not be saved."),
			),
	});

	const backdropProps = useModalDismiss({
		onClose,
		disabled: save.isPending,
	});

	const changeKind = (next: CollectionKind) => {
		setKind(next);
		const options = sortOptions(next);
		if (!options.some((option) => option.value === sort))
			setSort(DEFAULT_SORTS[next]);
	};

	const submit = () => {
		setError(null);
		if (!name.trim()) {
			setError("A collection needs a name.");
			return;
		}
		const input: CollectionInput = {
			name: name.trim(),
			description: description.trim(),
			kind,
			sort,
		};
		if (isRuleKind(kind)) {
			const built = buildRules(match, conditions);
			if ("error" in built) {
				setError(built.error);
				return;
			}
			input.rules = built.rules;
			if (kind === "seasonal") {
				input.seasonalStart = seasonalStart;
				input.seasonalEnd = seasonalEnd;
			}
		} else if (!editing || itemsChanged || initialKind !== "manual") {
			input.items = items.map(({ mediaType, id }) => ({ mediaType, id }));
		}
		save.mutate(input);
	};

	const title = editing ? `Edit ${collection.name}` : "New collection";

	return (
		<div
			className="fixed inset-0 z-[60] bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={title}
				className="relative w-full bg-background rounded-xl border border-border shadow-2xl overflow-y-auto"
				style={{ maxWidth: 920, maxHeight: "calc(100vh - 32px)" }}
			>
				<form
					className="space-y-6 p-6"
					onSubmit={(event) => {
						event.preventDefault();
						submit();
					}}
				>
					<div className="flex items-center justify-between gap-4">
						<h2 className="text-2xl font-bold">{title}</h2>
						<button
							type="button"
							onClick={onClose}
							disabled={save.isPending}
							aria-label="Close"
							className="watch-focus p-2 rounded-full bg-card text-foreground hover:bg-accent transition cursor-pointer"
						>
							<X className="w-6 h-6" />
						</button>
					</div>

					<div className="grid gap-4 sm:grid-cols-2">
						<div className="space-y-2">
							<label
								className="font-medium block"
								htmlFor="collection-name"
							>
								Name
							</label>
							<input
								id="collection-name"
								value={name}
								onChange={(event) =>
									setName(event.target.value)
								}
								maxLength={255}
								autoFocus
								data-spatial-default
								className={`watch-focus ${ruleFieldClass}`}
							/>
						</div>
						<div className="space-y-2">
							<p className="font-medium">Kind</p>
							<SelectDropdown
								value={kind}
								options={kindOptions(initialKind)}
								onChange={changeKind}
								ariaLabel="Kind"
								className={ruleDropdownClass}
							/>
						</div>
					</div>

					<div className="space-y-2">
						<label
							className="font-medium block"
							htmlFor="collection-description"
						>
							Description
						</label>
						<textarea
							id="collection-description"
							value={description}
							onChange={(event) =>
								setDescription(event.target.value)
							}
							maxLength={2000}
							rows={2}
							className={`watch-focus ${ruleFieldClass}`}
						/>
					</div>

					<div className="space-y-2" style={{ maxWidth: 360 }}>
						<p className="font-medium">Sort order</p>
						<SelectDropdown
							value={sort}
							options={sortOptions(kind)}
							onChange={setSort}
							ariaLabel="Sort order"
							className={ruleDropdownClass}
						/>
					</div>

					{kind === "seasonal" && (
						<div className="flex flex-wrap gap-6">
							<DayPicker
								label="Shown from"
								value={seasonalStart}
								onChange={setSeasonalStart}
							/>
							<DayPicker
								label="Shown until"
								value={seasonalEnd}
								onChange={setSeasonalEnd}
							/>
						</div>
					)}

					{isRuleKind(kind) ? (
						<>
							<section className="space-y-3">
								<p className="font-medium">Rules</p>
								<RuleBuilder
									match={match}
									conditions={conditions}
									onMatchChange={setMatch}
									onChange={setConditions}
								/>
							</section>
							<RulePreviewPanel
								match={match}
								conditions={conditions}
								sort={sort}
							/>
						</>
					) : (
						<ManualItems
							items={items}
							loading={
								editing &&
								initialKind === "manual" &&
								storedItems.isPending
							}
							onChange={(next) => {
								setItems(next);
								setItemsChanged(true);
							}}
						/>
					)}

					{error && (
						<p className="text-destructive" role="alert">
							{error}
						</p>
					)}

					<div className="flex flex-wrap items-center gap-3">
						<button
							type="submit"
							disabled={save.isPending}
							className="watch-focus inline-flex items-center gap-2 px-6 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer disabled:opacity-50"
						>
							{save.isPending && (
								<Loader2 className="w-5 h-5 animate-spin" />
							)}
							{editing ? "Save changes" : "Create collection"}
						</button>
						<button
							type="button"
							onClick={onClose}
							disabled={save.isPending}
							className="watch-focus px-5 py-3 rounded-lg bg-muted font-semibold hover:bg-accent transition cursor-pointer"
						>
							Cancel
						</button>
					</div>
				</form>
			</div>
		</div>
	);
}
