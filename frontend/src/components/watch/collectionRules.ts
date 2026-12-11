// The rule fields of smart and seasonal collections, their operators and values, mirroring
// the checks of the server's rule validation so the editor only sends rules it accepts.

import type { SelectOption } from "@/components/SelectDropdown";
import type {
	CollectionKind,
	CollectionRules,
	CollectionSort,
	RuleCondition,
	RuleField,
	RuleOperator,
	RuleValue,
} from "@/lib/api/watch";

// How a field's value is entered.
export type RuleValueKind =
	| "names"
	| "number"
	| "choice"
	| "boolean"
	| "choices";

export interface RuleFieldSpec {
	label: string;
	operators: RuleOperator[];
	valueKind: RuleValueKind;
	// Fixed choices of choice and choices fields.
	choices?: SelectOption<string>[];
	// Bounds of number fields.
	min?: number;
	max?: number;
	// Text after a number input, such as days.
	unit?: string;
	placeholder?: string;
}

export const MIN_YEAR = 1870;
export const MAX_YEAR = 2200;
export const MAX_ADDED_DAYS = 3650;
export const MAX_AGE = 21;
export const MAX_CONDITIONS = 20;
export const MAX_NAMES = 20;
export const MAX_NAME_LENGTH = 100;

const FIRST_DECADE = 1900;

function decadeChoices(): SelectOption<string>[] {
	const last = Math.floor(new Date().getFullYear() / 10) * 10;
	const choices: SelectOption<string>[] = [];
	for (let decade = last; decade >= FIRST_DECADE; decade -= 10) {
		choices.push({ value: String(decade), label: `${decade}s` });
	}
	return choices;
}

const AGE_CHOICES: SelectOption<string>[] = [
	0, 3, 6, 7, 9, 10, 12, 13, 14, 15, 16, 17, 18,
].map((age) => ({
	value: String(age),
	label: age === 0 ? "All ages" : `Age ${age}`,
}));

export const MEDIA_TYPE_CHOICES: SelectOption<string>[] = [
	{ value: "movie", label: "Movies" },
	{ value: "show", label: "Shows" },
	{ value: "anime", label: "Anime" },
	{ value: "album", label: "Albums" },
];

export const RESOLUTION_CHOICES: SelectOption<string>[] = [
	{ value: "2160p", label: "4K (2160p)" },
	{ value: "1080p", label: "1080p" },
	{ value: "720p", label: "720p" },
	{ value: "480p", label: "480p" },
];

export const RULE_FIELDS: Record<RuleField, RuleFieldSpec> = {
	genre: {
		label: "Genre",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	keyword: {
		label: "Theme",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	studio: {
		label: "Studio",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	director: {
		label: "Director or creator",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	decade: {
		label: "Decade",
		operators: ["is", "isNot"],
		valueKind: "choice",
		choices: decadeChoices(),
	},
	year: {
		label: "Year",
		operators: ["is", "isNot", "gte", "lte", "between"],
		valueKind: "number",
		min: MIN_YEAR,
		max: MAX_YEAR,
		placeholder: "Year",
	},
	resolution: {
		label: "Resolution",
		operators: ["is", "gte", "lte"],
		valueKind: "choice",
		choices: RESOLUTION_CHOICES,
	},
	hdr: {
		label: "HDR",
		operators: ["is"],
		valueKind: "boolean",
	},
	addedWithinDays: {
		label: "Added",
		operators: ["within"],
		valueKind: "number",
		min: 1,
		max: MAX_ADDED_DAYS,
		unit: "days",
		placeholder: "Days",
	},
	mediaType: {
		label: "Media type",
		operators: ["is", "isNot"],
		valueKind: "choices",
		choices: MEDIA_TYPE_CHOICES,
	},
	certificationMaxAge: {
		label: "Age rating",
		operators: ["lte"],
		valueKind: "choice",
		choices: AGE_CHOICES,
	},
	unwatchedInStartedSeries: {
		label: "Unwatched in a started series",
		operators: ["is"],
		valueKind: "boolean",
	},
	tmdbCollection: {
		label: "TMDB collection",
		operators: ["is"],
		valueKind: "number",
		min: 1,
		max: 2 ** 31 - 1,
		placeholder: "TMDB collection id",
	},
};

export const RULE_FIELD_OPTIONS: SelectOption<RuleField>[] = (
	Object.keys(RULE_FIELDS) as RuleField[]
).map((field) => ({ value: field, label: RULE_FIELDS[field].label }));

const OPERATOR_LABELS: Record<RuleOperator, string> = {
	includes: "includes",
	excludes: "does not include",
	is: "is",
	isNot: "is not",
	gte: "is at least",
	lte: "is at most",
	between: "is between",
	within: "within the last",
};

// The operators a field takes, as dropdown options.
export function operatorOptions(
	field: RuleField,
): SelectOption<RuleOperator>[] {
	return RULE_FIELDS[field].operators.map((op) => ({
		value: op,
		label: OPERATOR_LABELS[op],
	}));
}

// A condition being edited. Values stay as typed until the rules are built.
export interface DraftCondition {
	key: number;
	field: RuleField;
	op: RuleOperator;
	// Names of names fields and the types of choices fields.
	names: string[];
	// The typed or chosen value of number, choice and boolean fields.
	text: string;
	// The last year of a year range.
	textEnd: string;
}

let nextKey = 1;

export function newCondition(field: RuleField = "genre"): DraftCondition {
	const spec = RULE_FIELDS[field];
	return {
		key: nextKey++,
		field,
		op: spec.operators[0],
		names: [],
		text:
			spec.valueKind === "boolean"
				? "true"
				: spec.valueKind === "choice"
					? String(spec.choices?.[0]?.value ?? "")
					: "",
		textEnd: "",
	};
}

// A new field keeps nothing of the old one's value, and its first operator.
export function withField(
	condition: DraftCondition,
	field: RuleField,
): DraftCondition {
	return { ...newCondition(field), key: condition.key };
}

// An operator the field does not take falls back to its first one.
export function withOperator(
	condition: DraftCondition,
	op: RuleOperator,
): DraftCondition {
	const operators = RULE_FIELDS[condition.field].operators;
	return { ...condition, op: operators.includes(op) ? op : operators[0] };
}

function asList(value: RuleValue): (string | number)[] {
	if (Array.isArray(value)) return value;
	if (typeof value === "boolean") return [];
	return [value];
}

// A stored condition as a draft. Unknown fields become a genre condition.
export function draftFromCondition(condition: RuleCondition): DraftCondition {
	const field = condition.field in RULE_FIELDS ? condition.field : "genre";
	const spec = RULE_FIELDS[field];
	const draft = withOperator(
		{ ...newCondition(field), op: condition.op },
		condition.op,
	);
	if (spec.valueKind === "names" || spec.valueKind === "choices") {
		draft.names = asList(condition.value).map(String);
	} else if (spec.valueKind === "boolean") {
		draft.text = condition.value === false ? "false" : "true";
	} else if (
		draft.op === "between" &&
		Array.isArray(condition.value) &&
		condition.value.length === 2
	) {
		draft.text = String(condition.value[0]);
		draft.textEnd = String(condition.value[1]);
	} else if (!Array.isArray(condition.value)) {
		draft.text = String(condition.value);
	}
	return draft;
}

function wholeNumber(text: string, min: number, max: number): number | null {
	if (!/^\d+$/.test(text.trim())) return null;
	const number = Number(text.trim());
	return number >= min && number <= max ? number : null;
}

// The condition as the server takes it, or a plain reason it is not complete yet.
export function buildCondition(
	draft: DraftCondition,
): { condition: RuleCondition } | { error: string } {
	const spec = RULE_FIELDS[draft.field];
	const base = { field: draft.field, op: draft.op };
	switch (spec.valueKind) {
		case "names":
		case "choices": {
			if (draft.names.length === 0)
				return { error: `Add at least one value to ${spec.label}.` };
			return { condition: { ...base, value: draft.names } };
		}
		case "boolean":
			return { condition: { ...base, value: draft.text !== "false" } };
		case "choice": {
			if (!draft.text) return { error: `Choose a ${spec.label}.` };
			const isNumber = /^\d+$/.test(draft.text);
			return {
				condition: {
					...base,
					value: isNumber ? Number(draft.text) : draft.text,
				},
			};
		}
		case "number": {
			const min = spec.min ?? 0;
			const max = spec.max ?? Number.MAX_SAFE_INTEGER;
			const first = wholeNumber(draft.text, min, max);
			const range = `a whole number from ${min} to ${max}`;
			if (first === null)
				return { error: `${spec.label} needs ${range}.` };
			if (draft.op === "between") {
				const last = wholeNumber(draft.textEnd, min, max);
				if (last === null)
					return { error: `${spec.label} needs a last year.` };
				if (first > last)
					return {
						error: "The first year of a range must not be after the last year.",
					};
				return { condition: { ...base, value: [first, last] } };
			}
			return { condition: { ...base, value: first } };
		}
	}
}

// The rule set of the drafts, or the first reason one of them is not complete.
export function buildRules(
	match: "all" | "any",
	drafts: DraftCondition[],
): { rules: CollectionRules } | { error: string } {
	if (drafts.length === 0) return { error: "Add at least one condition." };
	if (drafts.length > MAX_CONDITIONS)
		return { error: `Rules take at most ${MAX_CONDITIONS} conditions.` };
	const conditions: RuleCondition[] = [];
	for (const draft of drafts) {
		const built = buildCondition(draft);
		if ("error" in built) return built;
		conditions.push(built.condition);
	}
	return { rules: { match, conditions } };
}

// Adds a name once, ignoring case, within the length and count limits.
export function addName(names: string[], name: string): string[] {
	const cleaned = name.trim().slice(0, MAX_NAME_LENGTH);
	if (!cleaned || names.length >= MAX_NAMES) return names;
	if (names.some((entry) => entry.toLowerCase() === cleaned.toLowerCase()))
		return names;
	return [...names, cleaned];
}

export const KIND_OPTIONS: SelectOption<CollectionKind>[] = [
	{
		value: "manual",
		label: "Manual",
		description: "Pick each item by hand",
	},
	{
		value: "smart",
		label: "Smart",
		description: "Items that match rules, kept up to date",
	},
	{
		value: "seasonal",
		label: "Seasonal",
		description: "Smart rules shown only between two days of the year",
	},
];

const FRANCHISE_OPTION: SelectOption<CollectionKind> = {
	value: "franchise",
	label: "Franchise",
	description: "The movies of one TMDB collection",
};

// The kinds the editor offers. A franchise collection keeps its kind as an option.
export function kindOptions(
	current: CollectionKind | null,
): SelectOption<CollectionKind>[] {
	return current === "franchise"
		? [...KIND_OPTIONS, FRANCHISE_OPTION]
		: KIND_OPTIONS;
}

export function isRuleKind(kind: CollectionKind): boolean {
	return kind !== "manual";
}

export const DEFAULT_SORTS: Record<CollectionKind, CollectionSort> = {
	manual: "manual",
	smart: "added",
	franchise: "year",
	seasonal: "rating",
};

const SORT_LABELS: Record<CollectionSort, string> = {
	manual: "In the order added to the collection",
	added: "Recently added first",
	title: "By title",
	year: "Oldest first",
	yearDesc: "Newest first",
	rating: "Highest rated first",
};

// Sort choices of a kind. The hand picked order exists only for manual collections.
export function sortOptions(
	kind: CollectionKind,
): SelectOption<CollectionSort>[] {
	const sorts: CollectionSort[] =
		kind === "manual"
			? ["manual", "added", "title", "year", "yearDesc", "rating"]
			: ["added", "title", "year", "yearDesc", "rating"];
	return sorts.map((sort) => ({ value: sort, label: SORT_LABELS[sort] }));
}

export const MONTH_OPTIONS: SelectOption<string>[] = [
	"January",
	"February",
	"March",
	"April",
	"May",
	"June",
	"July",
	"August",
	"September",
	"October",
	"November",
	"December",
].map((label, index) => ({
	value: String(index + 1).padStart(2, "0"),
	label,
}));

// Days in a month, with February counted for leap years so 02-29 can be chosen.
const MONTH_DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

export function dayOptions(month: string): SelectOption<string>[] {
	const days = MONTH_DAYS[Number(month) - 1] ?? 31;
	return Array.from({ length: days }, (_unused, index) => {
		const day = String(index + 1).padStart(2, "0");
		return { value: day, label: String(index + 1) };
	});
}

// An MM-DD day with its day clamped to the month's length.
export function seasonalDay(month: string, day: string): string {
	const days = MONTH_DAYS[Number(month) - 1] ?? 31;
	const clamped = Math.min(Math.max(Number(day) || 1, 1), days);
	return `${month}-${String(clamped).padStart(2, "0")}`;
}

// "12-01" reads as December 1.
export function seasonalDayLabel(value: string | null): string {
	if (!value) return "";
	const [month, day] = value.split("-");
	const name = MONTH_OPTIONS.find((option) => option.value === month)?.label;
	return name ? `${name} ${Number(day)}` : value;
}
