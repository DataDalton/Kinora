import { describe, expect, test } from "vitest";
import {
	buildSmartCondition,
	buildSmartRules,
	draftFromSmartCondition,
	newSmartCondition,
	smartFieldOptions,
	withSmartField,
	withSmartOperator,
} from "@/components/music/smartRules";

describe("smart playlist rules", () => {
	test("builds each kind of value the server takes", () => {
		const genre = { ...newSmartCondition("genre"), names: ["Jazz"] };
		expect(buildSmartCondition(genre)).toEqual({
			condition: { field: "genre", op: "includes", value: ["Jazz"] },
		});

		const liked = newSmartCondition("liked");
		expect(buildSmartCondition(liked)).toEqual({
			condition: { field: "liked", op: "is", value: true },
		});

		const rating = withSmartOperator(newSmartCondition("rating"), "gte");
		expect(buildSmartCondition(rating)).toEqual({
			condition: { field: "rating", op: "gte", value: 4 },
		});

		const unrated = withSmartOperator(
			newSmartCondition("rating"),
			"unrated",
		);
		expect(buildSmartCondition(unrated)).toEqual({
			condition: { field: "rating", op: "unrated", value: null },
		});

		const never = withSmartOperator(
			newSmartCondition("lastPlayed"),
			"never",
		);
		expect(buildSmartCondition(never)).toEqual({
			condition: { field: "lastPlayed", op: "never", value: null },
		});

		const years = {
			...withSmartOperator(newSmartCondition("year"), "between"),
			text: "1990",
			textEnd: "1999",
		};
		expect(buildSmartCondition(years)).toEqual({
			condition: { field: "year", op: "between", value: [1990, 1999] },
		});
	});

	test("length is typed in minutes and sent in seconds", () => {
		const draft = {
			...newSmartCondition("length"),
			op: "gte" as const,
			text: "5",
		};
		expect(buildSmartCondition(draft)).toEqual({
			condition: { field: "length", op: "gte", value: 300 },
		});
		expect(
			draftFromSmartCondition({ field: "length", op: "lte", value: 420 })
				.text,
		).toBe("7");
	});

	test("explains values the server would refuse", () => {
		expect(buildSmartCondition(newSmartCondition("genre"))).toEqual({
			error: "Add at least one value to Genre.",
		});
		const year = { ...newSmartCondition("year"), text: "12" };
		expect(buildSmartCondition(year)).toEqual({
			error: "Year needs a whole number from 1870 to 2200.",
		});
		const backwards = {
			...withSmartOperator(newSmartCondition("tempo"), "between"),
			text: "140",
			textEnd: "90",
		};
		expect(buildSmartCondition(backwards)).toEqual({
			error: "The first tempo must not be above the last.",
		});
		expect(buildSmartRules("all", [])).toEqual({
			error: "Add at least one condition.",
		});
	});

	test("stored rules come back as drafts unchanged", () => {
		const stored = [
			{
				field: "mood" as const,
				op: "includes" as const,
				value: ["calm"],
			},
			{ field: "explicit" as const, op: "is" as const, value: false },
			{
				field: "playCount" as const,
				op: "between" as const,
				value: [2, 9] as [number, number],
			},
		];
		const drafts = stored.map(draftFromSmartCondition);
		expect(buildSmartRules("any", drafts)).toEqual({
			rules: { match: "any", conditions: stored },
		});
	});

	test("a new field drops the old value and an unknown operator falls back", () => {
		const draft = { ...newSmartCondition("genre"), names: ["Rock"] };
		const moved = withSmartField(draft, "tempo");
		expect(moved).toMatchObject({ field: "tempo", op: "gte", names: [] });
		expect(moved.key).toBe(draft.key);
		expect(withSmartOperator(moved, "includes").op).toBe("gte");
	});

	test("kids profiles get no explicit field", () => {
		const fields = (isKids: boolean) =>
			smartFieldOptions(isKids).map((option) => option.value);
		expect(fields(false)).toContain("explicit");
		expect(fields(true)).not.toContain("explicit");
		expect(fields(true)).toContain("mood");
	});
});
