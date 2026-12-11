// The rule fields of smart playlists, their operators and values, mirroring the checks of
// the server's music rule validation so the editor only sends rules it accepts.

import type { SelectOption } from "@/components/SelectDropdown";
import type {
	SmartCondition,
	SmartField,
	SmartOperator,
	SmartRules,
	SmartSort,
	SmartValue,
} from "@/lib/api/musicLibrary";

export type SmartValueKind =
	| "names"
	| "choices"
	| "number"
	| "rating"
	| "boolean"
	| "none";

export interface SmartFieldSpec {
	label: string;
	operators: SmartOperator[];
	valueKind: SmartValueKind;
	choices?: SelectOption<string>[];
	min?: number;
	max?: number;
	unit?: string;
	placeholder?: string;
	// Entered in minutes and sent in seconds.
	minutes?: boolean;
}

export const MAX_CONDITIONS = 20;
export const MAX_TRACK_LIMIT = 5000;
const MAX_DAYS = 36500;

export const MOOD_CHOICES: SelectOption<string>[] = [
	{ value: "calm", label: "Calm" },
	{ value: "focus", label: "Focus" },
	{ value: "workout", label: "Workout" },
	{ value: "party", label: "Party" },
];

export const SMART_FIELDS: Record<SmartField, SmartFieldSpec> = {
	genre: {
		label: "Genre",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	artist: {
		label: "Artist",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	album: {
		label: "Album",
		operators: ["includes", "excludes"],
		valueKind: "names",
	},
	mood: {
		label: "Mood",
		operators: ["includes", "excludes"],
		valueKind: "choices",
		choices: MOOD_CHOICES,
	},
	year: {
		label: "Year",
		operators: ["is", "isNot", "gte", "lte", "between"],
		valueKind: "number",
		min: 1870,
		max: 2200,
		placeholder: "Year",
	},
	rating: {
		label: "Your rating",
		operators: ["is", "gte", "lte", "unrated"],
		valueKind: "rating",
	},
	liked: { label: "Liked", operators: ["is"], valueKind: "boolean" },
	playCount: {
		label: "Play count",
		operators: ["is", "gte", "lte", "between"],
		valueKind: "number",
		min: 0,
		max: 1_000_000,
		unit: "plays",
		placeholder: "Plays",
	},
	lastPlayed: {
		label: "Last played",
		operators: ["within", "notWithin", "never"],
		valueKind: "number",
		min: 1,
		max: MAX_DAYS,
		unit: "days",
		placeholder: "Days",
	},
	addedDate: {
		label: "Added",
		operators: ["within", "notWithin"],
		valueKind: "number",
		min: 1,
		max: MAX_DAYS,
		unit: "days",
		placeholder: "Days",
	},
	length: {
		label: "Length",
		operators: ["gte", "lte", "between"],
		valueKind: "number",
		min: 0,
		max: 24 * 60,
		unit: "minutes",
		placeholder: "Minutes",
		minutes: true,
	},
	explicit: { label: "Explicit", operators: ["is"], valueKind: "boolean" },
	tempo: {
		label: "Tempo",
		operators: ["gte", "lte", "between"],
		valueKind: "number",
		min: 20,
		max: 400,
		unit: "BPM",
		placeholder: "BPM",
	},
};

// The fields a profile may use. Kids profiles never see explicit songs, so they get no
// explicit field.
export function smartFieldOptions(isKids: boolean): SelectOption<SmartField>[] {
	return (Object.keys(SMART_FIELDS) as SmartField[])
		.filter((field) => !(isKids && field === "explicit"))
		.map((field) => ({ value: field, label: SMART_FIELDS[field].label }));
}

const OPERATOR_LABELS: Record<SmartOperator, string> = {
	includes: "includes",
	excludes: "does not include",
	is: "is",
	isNot: "is not",
	gte: "is at least",
	lte: "is at most",
	between: "is between",
	unrated: "is not set",
	within: "within the last",
	notWithin: "not within the last",
	never: "never",
};

export function smartOperatorOptions(
	field: SmartField,
): SelectOption<SmartOperator>[] {
	return SMART_FIELDS[field].operators.map((op) => ({
		value: op,
		label: OPERATOR_LABELS[op],
	}));
}

export const RATING_CHOICES: SelectOption<string>[] = [1, 2, 3, 4, 5].map(
	(stars) => ({
		value: String(stars),
		label: stars === 1 ? "1 star" : `${stars} stars`,
	}),
);

export const SORT_OPTIONS: SelectOption<SmartSort>[] = [
	{ value: "random", label: "Shuffled daily" },
	{ value: "added", label: "Recently added" },
	{ value: "title", label: "Title" },
	{ value: "artist", label: "Artist" },
	{ value: "album", label: "Album" },
	{ value: "year", label: "Newest first" },
	{ value: "playCount", label: "Most played" },
	{ value: "lastPlayed", label: "Recently played" },
	{ value: "rating", label: "Highest rated" },
	{ value: "tempo", label: "Tempo" },
	{ value: "energy", label: "Energy" },
];

export interface SmartDraft {
	key: number;
	field: SmartField;
	op: SmartOperator;
	names: string[];
	text: string;
	textEnd: string;
}

let nextKey = 1;

export function newSmartCondition(field: SmartField = "genre"): SmartDraft {
	const spec = SMART_FIELDS[field];
	return {
		key: nextKey++,
		field,
		op: spec.operators[0],
		names: [],
		text:
			spec.valueKind === "boolean"
				? "true"
				: spec.valueKind === "rating"
					? "4"
					: "",
		textEnd: "",
	};
}

export function withSmartField(
	draft: SmartDraft,
	field: SmartField,
): SmartDraft {
	return { ...newSmartCondition(field), key: draft.key };
}

export function withSmartOperator(
	draft: SmartDraft,
	op: SmartOperator,
): SmartDraft {
	const operators = SMART_FIELDS[draft.field].operators;
	return { ...draft, op: operators.includes(op) ? op : operators[0] };
}

// Whether the operator takes a value at all.
export function needsValue(draft: SmartDraft): boolean {
	return !(draft.op === "unrated" || draft.op === "never");
}

function shown(value: number, spec: SmartFieldSpec): string {
	return String(spec.minutes ? Math.round(value / 60) : value);
}

export function draftFromSmartCondition(condition: SmartCondition): SmartDraft {
	const field = condition.field in SMART_FIELDS ? condition.field : "genre";
	const spec = SMART_FIELDS[field];
	const draft = withSmartOperator(
		{ ...newSmartCondition(field), op: condition.op },
		condition.op,
	);
	const value = condition.value;
	if (spec.valueKind === "names" || spec.valueKind === "choices") {
		draft.names = Array.isArray(value) ? value.map(String) : [];
	} else if (spec.valueKind === "boolean") {
		draft.text = value === false ? "false" : "true";
	} else if (Array.isArray(value) && value.length === 2) {
		draft.text = shown(Number(value[0]), spec);
		draft.textEnd = shown(Number(value[1]), spec);
	} else if (typeof value === "number") {
		draft.text = shown(value, spec);
	}
	return draft;
}

function wholeNumber(text: string, min: number, max: number): number | null {
	if (!/^\d+$/.test(text.trim())) return null;
	const number = Number(text.trim());
	return number >= min && number <= max ? number : null;
}

export function buildSmartCondition(
	draft: SmartDraft,
): { condition: SmartCondition } | { error: string } {
	const spec = SMART_FIELDS[draft.field];
	const base = { field: draft.field, op: draft.op };
	if (!needsValue(draft)) return { condition: { ...base, value: null } };
	switch (spec.valueKind) {
		case "names":
		case "choices":
			if (draft.names.length === 0)
				return { error: `Add at least one value to ${spec.label}.` };
			return { condition: { ...base, value: draft.names } };
		case "boolean":
			return { condition: { ...base, value: draft.text !== "false" } };
		case "rating":
			return { condition: { ...base, value: Number(draft.text) || 1 } };
		case "none":
			return { condition: { ...base, value: null } };
		case "number": {
			const min = spec.min ?? 0;
			const max = spec.max ?? Number.MAX_SAFE_INTEGER;
			const scale = spec.minutes ? 60 : 1;
			const range = `a whole number from ${min} to ${max}`;
			const first = wholeNumber(draft.text, min, max);
			if (first === null)
				return { error: `${spec.label} needs ${range}.` };
			if (draft.op !== "between")
				return { condition: { ...base, value: first * scale } };
			const last = wholeNumber(draft.textEnd, min, max);
			if (last === null)
				return { error: `${spec.label} needs ${range} to end at.` };
			if (first > last)
				return {
					error: `The first ${spec.label.toLowerCase()} must not be above the last.`,
				};
			const value: SmartValue = [first * scale, last * scale];
			return { condition: { ...base, value } };
		}
	}
}

export function buildSmartRules(
	match: "all" | "any",
	drafts: SmartDraft[],
): { rules: SmartRules } | { error: string } {
	if (drafts.length === 0) return { error: "Add at least one condition." };
	const conditions: SmartCondition[] = [];
	for (const draft of drafts) {
		const built = buildSmartCondition(draft);
		if ("error" in built) return built;
		conditions.push(built.condition);
	}
	return { rules: { match, conditions } };
}
