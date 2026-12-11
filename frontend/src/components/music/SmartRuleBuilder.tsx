"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2, X } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import {
	ruleDropdownClass,
	ruleFieldClass,
} from "@/components/watch/RuleBuilder";
import { api } from "@/lib/api";
import type { SmartField, SmartOperator } from "@/lib/api/musicLibrary";
import {
	MAX_CONDITIONS,
	needsValue,
	newSmartCondition,
	RATING_CHOICES,
	SMART_FIELDS,
	smartFieldOptions,
	smartOperatorOptions,
	withSmartField,
	withSmartOperator,
	type SmartDraft,
} from "./smartRules";

const MATCH_OPTIONS: SelectOption<"all" | "any">[] = [
	{ value: "all", label: "Match all conditions" },
	{ value: "any", label: "Match any condition" },
];

const BOOLEAN_OPTIONS: SelectOption<string>[] = [
	{ value: "true", label: "Yes" },
	{ value: "false", label: "No" },
];

const MAX_SUGGESTIONS = 100;

interface NamedCount {
	name: string;
	count: number;
}

// Music genres, most used first, for genre conditions.
function useMusicGenres(enabled: boolean): NamedCount[] {
	const { data } = useQuery({
		queryKey: ["libraryGenres", "music"],
		queryFn: async () => {
			const response = await api.get("/music/genres");
			return (response.data?.genres ?? []) as NamedCount[];
		},
		enabled,
		staleTime: 5 * 60 * 1000,
	});
	return Array.isArray(data) ? data : [];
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
	draft,
	suggestions,
	onChange,
}: {
	draft: SmartDraft;
	suggestions: NamedCount[];
	onChange: (names: string[]) => void;
}) {
	const [typed, setTyped] = useState("");
	const spec = SMART_FIELDS[draft.field];
	const chosen = new Set(draft.names.map((name) => name.toLowerCase()));
	const add = (name: string) => {
		const trimmed = name.trim();
		if (!trimmed || chosen.has(trimmed.toLowerCase())) return;
		onChange([...draft.names, trimmed]);
	};
	const options: SelectOption<string>[] = suggestions
		.filter((entry) => !chosen.has(entry.name.toLowerCase()))
		.slice(0, MAX_SUGGESTIONS)
		.map((entry) => ({
			value: entry.name,
			label: entry.name,
			description: `${entry.count} ${entry.count === 1 ? "album" : "albums"}`,
		}));

	return (
		<div
			className="flex flex-col gap-2 min-w-0"
			style={{ flex: "1 1 240px" }}
		>
			{draft.names.length > 0 && (
				<div className="flex flex-wrap gap-2">
					{draft.names.map((name) => (
						<Chip
							key={name}
							label={name}
							onRemove={() =>
								onChange(
									draft.names.filter(
										(entry) => entry !== name,
									),
								)
							}
						/>
					))}
				</div>
			)}
			<div className="flex flex-wrap gap-2">
				<div
					className="flex gap-2 min-w-0"
					style={{ flex: "1 1 180px" }}
				>
					<input
						value={typed}
						onChange={(event) => setTyped(event.target.value)}
						onKeyDown={(event) => {
							if (event.key === "Enter") {
								event.preventDefault();
								add(typed);
								setTyped("");
							}
						}}
						placeholder={`Type a ${spec.label.toLowerCase()}`}
						aria-label={`${spec.label} to add`}
						className={`watch-focus ${ruleFieldClass}`}
					/>
					<button
						type="button"
						onClick={() => {
							add(typed);
							setTyped("");
						}}
						disabled={!typed.trim()}
						aria-label={`Add ${spec.label.toLowerCase()}`}
						className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
					>
						<Plus className="w-4 h-4" />
					</button>
				</div>
				{options.length > 0 && (
					<div style={{ width: 220, maxWidth: "100%" }}>
						<SelectDropdown
							value=""
							options={options}
							onChange={add}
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

function NumberInput({
	value,
	onChange,
	label,
	placeholder,
}: {
	value: string;
	onChange: (value: string) => void;
	label: string;
	placeholder?: string;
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
			className={`watch-focus ${ruleFieldClass}`}
			style={{ width: 140 }}
		/>
	);
}

function ConditionValue({
	draft,
	genres,
	onChange,
}: {
	draft: SmartDraft;
	genres: NamedCount[];
	onChange: (draft: SmartDraft) => void;
}) {
	const spec = SMART_FIELDS[draft.field];
	if (!needsValue(draft)) return null;
	switch (spec.valueKind) {
		case "names":
			return (
				<NamesValue
					draft={draft}
					suggestions={draft.field === "genre" ? genres : []}
					onChange={(names) => onChange({ ...draft, names })}
				/>
			);
		case "choices": {
			const choices = spec.choices ?? [];
			const remaining = choices.filter(
				(choice) => !draft.names.includes(choice.value),
			);
			return (
				<div
					className="flex flex-wrap gap-2 min-w-0 items-center"
					style={{ flex: "1 1 240px" }}
				>
					{draft.names.map((value) => (
						<Chip
							key={value}
							label={
								choices.find((choice) => choice.value === value)
									?.label ?? value
							}
							onRemove={() =>
								onChange({
									...draft,
									names: draft.names.filter(
										(entry) => entry !== value,
									),
								})
							}
						/>
					))}
					{remaining.length > 0 && (
						<div style={{ width: 200, maxWidth: "100%" }}>
							<SelectDropdown
								value=""
								options={remaining}
								onChange={(value) =>
									onChange({
										...draft,
										names: [...draft.names, value],
									})
								}
								placeholder={`Add a ${spec.label.toLowerCase()}`}
								ariaLabel={`${spec.label} to add`}
								className={ruleDropdownClass}
							/>
						</div>
					)}
				</div>
			);
		}
		case "boolean":
			return (
				<div style={{ width: 140 }}>
					<SelectDropdown
						value={draft.text}
						options={BOOLEAN_OPTIONS}
						onChange={(text) => onChange({ ...draft, text })}
						ariaLabel={`${spec.label} value`}
						className={ruleDropdownClass}
					/>
				</div>
			);
		case "rating":
			return (
				<div style={{ width: 160 }}>
					<SelectDropdown
						value={draft.text}
						options={RATING_CHOICES}
						onChange={(text) => onChange({ ...draft, text })}
						ariaLabel={`${spec.label} value`}
						className={ruleDropdownClass}
					/>
				</div>
			);
		case "number":
			return (
				<div className="flex flex-wrap items-center gap-2">
					<NumberInput
						value={draft.text}
						onChange={(text) => onChange({ ...draft, text })}
						label={
							draft.op === "between"
								? `First ${spec.label.toLowerCase()}`
								: `${spec.label} value`
						}
						placeholder={spec.placeholder}
					/>
					{draft.op === "between" && (
						<>
							<span className="text-muted-foreground">and</span>
							<NumberInput
								value={draft.textEnd}
								onChange={(textEnd) =>
									onChange({ ...draft, textEnd })
								}
								label={`Last ${spec.label.toLowerCase()}`}
								placeholder={spec.placeholder}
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
		default:
			return null;
	}
}

interface SmartRuleBuilderProps {
	match: "all" | "any";
	conditions: SmartDraft[];
	isKids: boolean;
	onMatchChange: (match: "all" | "any") => void;
	onChange: (conditions: SmartDraft[]) => void;
}

// The conditions of a smart playlist, one row per condition with its field, operator and
// value, in the style of the smart collection editor.
export default function SmartRuleBuilder({
	match,
	conditions,
	isKids,
	onMatchChange,
	onChange,
}: SmartRuleBuilderProps) {
	const genres = useMusicGenres(
		conditions.some((condition) => condition.field === "genre"),
	);
	const fieldOptions = smartFieldOptions(isKids);
	const replace = (index: number, draft: SmartDraft) =>
		onChange(
			conditions.map((entry, position) =>
				position === index ? draft : entry,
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
				{conditions.map((draft, index) => (
					<li
						key={draft.key}
						className="flex flex-wrap items-start gap-2 p-3 rounded-xl border border-border bg-card"
						aria-label={`Condition ${index + 1}`}
					>
						<div style={{ width: 200, maxWidth: "100%" }}>
							<SelectDropdown
								value={draft.field}
								options={fieldOptions}
								onChange={(field: SmartField) =>
									replace(index, withSmartField(draft, field))
								}
								ariaLabel={`Field of condition ${index + 1}`}
								className={ruleDropdownClass}
								menuWidth={240}
							/>
						</div>
						<div style={{ width: 200, maxWidth: "100%" }}>
							<SelectDropdown
								value={draft.op}
								options={smartOperatorOptions(draft.field)}
								onChange={(op: SmartOperator) =>
									replace(index, withSmartOperator(draft, op))
								}
								ariaLabel={`Operator of condition ${index + 1}`}
								className={ruleDropdownClass}
							/>
						</div>
						<ConditionValue
							draft={draft}
							genres={genres}
							onChange={(next) => replace(index, next)}
						/>
						<button
							type="button"
							onClick={() =>
								onChange(
									conditions.filter(
										(entry) => entry.key !== draft.key,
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
				onClick={() => onChange([...conditions, newSmartCondition()])}
				disabled={conditions.length >= MAX_CONDITIONS}
				className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
			>
				<Plus className="w-4 h-4" />
				Add condition
			</button>
		</div>
	);
}
