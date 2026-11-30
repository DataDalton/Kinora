import type {
	AutomationLimits,
	AutomationSettings,
	DiskFreeUnit,
	IndexerRuleDefaults,
	IndexerSeedRule,
} from "@/types/downloads";

export type NumberRange = { min: number; max: number; step: number };

// The slider range of one automation field. A field with no bound on one side
// takes the value itself on that side, so the slider never cuts it off.
export function fieldRange(
	limits: AutomationLimits,
	field: keyof AutomationSettings,
	value: number,
): NumberRange {
	const bounds = limits.fields[field] ?? {};
	return {
		min: bounds.min ?? Math.min(value, 0),
		max: bounds.max ?? value,
		step: 1,
	};
}

// The slider range of the minimum free space in the given unit.
export function diskRange(
	limits: AutomationLimits,
	unit: DiskFreeUnit,
): NumberRange {
	const { min, max, step } = limits.disk_min_free_by_unit[unit];
	return { min, max, step };
}

// The value the minimum free space switches to when the unit changes.
export function diskDefault(
	limits: AutomationLimits,
	unit: DiskFreeUnit,
): number {
	return limits.disk_min_free_by_unit[unit].default;
}

// Keeps a typed value inside the range the server accepts.
export function clampToRange(value: number, range: NumberRange): number {
	return Math.min(Math.max(value, range.min), range.max);
}

// A new indexer rule form, filled with the server's defaults.
export function newIndexerRule(defaults: IndexerRuleDefaults): IndexerSeedRule {
	return { indexer: "", ...defaults };
}
