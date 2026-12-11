"use client";

import { useState } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { Plus, Trash2, X } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { usePermissions } from "@/contexts/PermissionContext";
import { api } from "@/lib/api";
import {
	getRuleSuggestions,
	WATCH_QUERY_KEY,
	type RuleField,
	type RuleOperator,
} from "@/lib/api/watch";
import {
	addName,
	MAX_CONDITIONS,
	newCondition,
	operatorOptions,
	RULE_FIELD_OPTIONS,
	RULE_FIELDS,
	withField,
	withOperator,
	type DraftCondition,
} from "./collectionRules";

export const ruleFieldClass =
	"w-full px-4 py-3 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-base";
export const ruleDropdownClass =
	"watch-focus w-full flex items-center justify-between gap-2 px-4 py-3 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-base text-left cursor-pointer disabled:opacity-50";

const MATCH_OPTIONS: SelectOption<"all" | "any">[] = [
	{ value: "all", label: "Match all conditions" },
	{ value: "any", label: "Match any condition" },
];

const BOOLEAN_OPTIONS: SelectOption<string>[] = [
	{ value: "true", label: "Yes" },
	{ value: "false", label: "No" },
];

// Libraries with a genre list, and the media type each one's view permission is named by.
const GENRE_LIBRARIES = [
	{ library: "movies", mediaType: "movies" },
	{ library: "shows", mediaType: "shows" },
	{ library: "anime", mediaType: "anime" },
	{ library: "music", mediaType: "music" },
] as const;

// Suggestions shown in a dropdown at most.
const MAX_SUGGESTIONS = 100;

interface NamedCount {
	name: string;
	count: number;
}

// Genre names of every library the user may view, most used first.
function useGenreSuggestions(enabled: boolean): NamedCount[] {
	const { canView } = usePermissions();
	const libraries = GENRE_LIBRARIES.filter(({ mediaType }) =>
		canView(mediaType),
	);
	const results = useQueries({
		queries: libraries.map(({ library }) => ({
			queryKey: ["libraryGenres", library],
			queryFn: async () => {
				const response = await api.get(`/${library}/genres`);
				return (response.data?.genres ?? []) as NamedCount[];
			},
			enabled,
			staleTime: 5 * 60 * 1000,
		})),
	});
	const counts = new Map<string, NamedCount>();
	for (const result of results) {
		for (const genre of Array.isArray(result.data) ? result.data : []) {
			if (!genre?.name) continue;
			const key = genre.name.toLowerCase();
			const existing = counts.get(key);
			counts.set(key, {
				name: existing?.name ?? genre.name,
				count: (existing?.count ?? 0) + (genre.count ?? 0),
			});
		}
	}
	return [...counts.values()].sort(
		(first, second) =>
			second.count - first.count || first.name.localeCompare(second.name),
	);
}

function useStoredSuggestions(
	field: "keyword" | "studio" | "director",
	enabled: boolean,
): NamedCount[] {
	const { data } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "ruleSuggestions", field],
		queryFn: () => getRuleSuggestions(field),
		enabled,
		staleTime: 5 * 60 * 1000,
	});
	return data ?? [];
}

// Suggested names for every names field the conditions use.
function useNameSuggestions(
	conditions: DraftCondition[],
): Partial<Record<RuleField, NamedCount[]>> {
	const uses = (field: RuleField) =>
		conditions.some((condition) => condition.field === field);
	return {
		genre: useGenreSuggestions(uses("genre")),
		keyword: useStoredSuggestions("keyword", uses("keyword")),
		studio: useStoredSuggestions("studio", uses("studio")),
		director: useStoredSuggestions("director", uses("director")),
	};
}

function Chip({ label, onRemove }: { label: string; onRemove: () => void }) {
	return (
		<button
			type="button"
			onClick={onRemove}
			aria-label={`Remove ${label}`}
			className="watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer"
		>
			{label}
			<X className="w-4 h-4" />
		</button>
	);
}

function NamesValue({
	condition,
	suggestions,
	onChange,
}: {
	condition: DraftCondition;
	suggestions: NamedCount[];
	onChange: (names: string[]) => void;
}) {
	const [typed, setTyped] = useState("");
	const spec = RULE_FIELDS[condition.field];
	const chosen = new Set(condition.names.map((name) => name.toLowerCase()));
	const options: SelectOption<string>[] = suggestions
		.filter((entry) => !chosen.has(entry.name.toLowerCase()))
		.slice(0, MAX_SUGGESTIONS)
		.map((entry) => ({
			value: entry.name,
			label: entry.name,
			description: `${entry.count} ${entry.count === 1 ? "item" : "items"}`,
		}));

	const addTyped = () => {
		if (!typed.trim()) return;
		onChange(addName(condition.names, typed));
		setTyped("");
	};

	return (
		<div className="flex flex-col gap-2 flex-1 min-w-0">
			{condition.names.length > 0 && (
				<div className="flex flex-wrap gap-2">
					{condition.names.map((name) => (
						<Chip
							key={name}
							label={name}
							onRemove={() =>
								onChange(
									condition.names.filter(
										(entry) => entry !== name,
									),
								)
							}
						/>
					))}
				</div>
			)}
			<div className="flex flex-wrap gap-2">
				<div className="flex gap-2 flex-1" style={{ minWidth: 200 }}>
					<input
						value={typed}
						onChange={(event) => setTyped(event.target.value)}
						onKeyDown={(event) => {
							if (event.key === "Enter") {
								event.preventDefault();
								addTyped();
							}
						}}
						placeholder={`Type a ${spec.label.toLowerCase()}`}
						aria-label={`${spec.label} to add`}
						className={`watch-focus ${ruleFieldClass}`}
					/>
					<button
						type="button"
						onClick={addTyped}
						disabled={!typed.trim()}
						aria-label={`Add ${spec.label.toLowerCase()}`}
						className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
					>
						<Plus className="w-4 h-4" />
					</button>
				</div>
				{options.length > 0 && (
					<div style={{ width: 220 }}>
						<SelectDropdown
							value=""
							options={options}
							onChange={(name) =>
								onChange(addName(condition.names, name))
							}
							placeholder="Suggestions"
							ariaLabel={`${spec.label} suggestions`}
							className={ruleDropdownClass}
							menuWidth={280}
						/>
					</div>
				)}
			</div>
		</div>
	);
}

function ChoicesValue({
	condition,
	onChange,
}: {
	condition: DraftCondition;
	onChange: (names: string[]) => void;
}) {
	const spec = RULE_FIELDS[condition.field];
	const choices = spec.choices ?? [];
	const labelOf = (value: string) =>
		choices.find((choice) => choice.value === value)?.label ?? value;
	const remaining = choices.filter(
		(choice) => !condition.names.includes(choice.value),
	);
	return (
		<div className="flex flex-wrap gap-2 flex-1 min-w-0 items-center">
			{condition.names.map((value) => (
				<Chip
					key={value}
					label={labelOf(value)}
					onRemove={() =>
						onChange(
							condition.names.filter((entry) => entry !== value),
						)
					}
				/>
			))}
			{remaining.length > 0 && (
				<div style={{ width: 200 }}>
					<SelectDropdown
						value=""
						options={remaining}
						onChange={(value) =>
							onChange([...condition.names, value])
						}
						placeholder="Add a type"
						ariaLabel={`${spec.label} to add`}
						className={ruleDropdownClass}
					/>
				</div>
			)}
		</div>
	);
}

function NumberInput({
	value,
	onChange,
	label,
	placeholder,
	min,
	max,
}: {
	value: string;
	onChange: (value: string) => void;
	label: string;
	placeholder?: string;
	min?: number;
	max?: number;
}) {
	return (
		<input
			type="text"
			inputMode="numeric"
			value={value}
			onChange={(event) =>
				onChange(event.target.value.replace(/[^\d]/g, ""))
			}
			placeholder={placeholder}
			aria-label={label}
			aria-valuemin={min}
			aria-valuemax={max}
			className={`watch-focus ${ruleFieldClass}`}
			style={{ width: 160 }}
		/>
	);
}

function ConditionValue({
	condition,
	suggestions,
	onChange,
}: {
	condition: DraftCondition;
	suggestions: NamedCount[];
	onChange: (condition: DraftCondition) => void;
}) {
	const spec = RULE_FIELDS[condition.field];
	switch (spec.valueKind) {
		case "names":
			return (
				<NamesValue
					condition={condition}
					suggestions={suggestions}
					onChange={(names) => onChange({ ...condition, names })}
				/>
			);
		case "choices":
			return (
				<ChoicesValue
					condition={condition}
					onChange={(names) => onChange({ ...condition, names })}
				/>
			);
		case "boolean":
			return (
				<div style={{ width: 140 }}>
					<SelectDropdown
						value={condition.text}
						options={BOOLEAN_OPTIONS}
						onChange={(text) => onChange({ ...condition, text })}
						ariaLabel={`${spec.label} value`}
						className={ruleDropdownClass}
					/>
				</div>
			);
		case "choice":
			return (
				<div style={{ width: 200 }}>
					<SelectDropdown
						value={condition.text}
						options={spec.choices ?? []}
						onChange={(text) => onChange({ ...condition, text })}
						ariaLabel={`${spec.label} value`}
						className={ruleDropdownClass}
					/>
				</div>
			);
		case "number":
			return (
				<div className="flex flex-wrap items-center gap-2">
					<NumberInput
						value={condition.text}
						onChange={(text) => onChange({ ...condition, text })}
						label={
							condition.op === "between"
								? `First ${spec.label.toLowerCase()}`
								: `${spec.label} value`
						}
						placeholder={spec.placeholder}
						min={spec.min}
						max={spec.max}
					/>
					{condition.op === "between" && (
						<>
							<span className="text-muted-foreground">and</span>
							<NumberInput
								value={condition.textEnd}
								onChange={(textEnd) =>
									onChange({ ...condition, textEnd })
								}
								label={`Last ${spec.label.toLowerCase()}`}
								placeholder={spec.placeholder}
								min={spec.min}
								max={spec.max}
							/>
						</>
					)}
					{spec.unit && (
						<span className="text-muted-foreground">
							{spec.unit}
						</span>
					)}
				</div>
			);
	}
}

interface RuleBuilderProps {
	match: "all" | "any";
	conditions: DraftCondition[];
	onMatchChange: (match: "all" | "any") => void;
	onChange: (conditions: DraftCondition[]) => void;
}

// One row per condition with its field, an operator the field takes and a value, plus
// whether all or any of the conditions must match.
export default function RuleBuilder({
	match,
	conditions,
	onMatchChange,
	onChange,
}: RuleBuilderProps) {
	const suggestions = useNameSuggestions(conditions);

	const replace = (index: number, condition: DraftCondition) =>
		onChange(
			conditions.map((entry, position) =>
				position === index ? condition : entry,
			),
		);

	return (
		<div className="space-y-4">
			<div style={{ maxWidth: 280 }}>
				<SelectDropdown
					value={match}
					options={MATCH_OPTIONS}
					onChange={onMatchChange}
					ariaLabel="How conditions combine"
					className={ruleDropdownClass}
				/>
			</div>
			<ul className="space-y-3" aria-label="Conditions">
				{conditions.map((condition, index) => (
					<li
						key={condition.key}
						className="flex flex-wrap items-start gap-2 p-3 rounded-xl border border-border bg-card"
						aria-label={`Condition ${index + 1}`}
					>
						<div style={{ width: 220 }}>
							<SelectDropdown
								value={condition.field}
								options={RULE_FIELD_OPTIONS}
								onChange={(field: RuleField) =>
									replace(index, withField(condition, field))
								}
								ariaLabel={`Field of condition ${index + 1}`}
								className={ruleDropdownClass}
								menuWidth={260}
							/>
						</div>
						<div style={{ width: 180 }}>
							<SelectDropdown
								value={condition.op}
								options={operatorOptions(condition.field)}
								onChange={(op: RuleOperator) =>
									replace(index, withOperator(condition, op))
								}
								ariaLabel={`Operator of condition ${index + 1}`}
								className={ruleDropdownClass}
							/>
						</div>
						<ConditionValue
							condition={condition}
							suggestions={suggestions[condition.field] ?? []}
							onChange={(next) => replace(index, next)}
						/>
						<button
							type="button"
							onClick={() =>
								onChange(
									conditions.filter(
										(entry) => entry.key !== condition.key,
									),
								)
							}
							aria-label={`Remove condition ${index + 1}`}
							className="watch-focus p-3 rounded-lg text-destructive hover:bg-destructive/10 transition cursor-pointer"
						>
							<Trash2 className="w-5 h-5" />
						</button>
					</li>
				))}
			</ul>
			<button
				type="button"
				onClick={() => onChange([...conditions, newCondition()])}
				disabled={conditions.length >= MAX_CONDITIONS}
				className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
			>
				<Plus className="w-4 h-4" />
				Add condition
			</button>
		</div>
	);
}
