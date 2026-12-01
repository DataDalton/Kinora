import { describe, expect, test } from "vitest";
import { apiErrorMessage } from "@/lib/apiError";
import { errorDetail } from "@/components/settings/mesh/meshUtils";

const withDetail = (detail: unknown) => ({ response: { data: { detail } } });

describe("apiErrorMessage", () => {
	test("returns a string detail as it is", () => {
		expect(apiErrorMessage(withDetail("Key rejected"), "Failed")).toBe(
			"Key rejected",
		);
	});

	test("turns a validation error list into text", () => {
		const detail = [
			{
				type: "string_too_short",
				loc: ["body", "api_key"],
				msg: "String should have at least 32 characters",
				input: "abc",
			},
			{ type: "missing", loc: ["body", "x"], msg: "Field required" },
		];
		const message = apiErrorMessage(withDetail(detail), "Failed");
		expect(typeof message).toBe("string");
		expect(message).toBe(
			"String should have at least 32 characters. Field required",
		);
	});

	test("reads the message of a coded refusal", () => {
		expect(
			apiErrorMessage(
				withDetail({ code: "locked", message: "Import is locked" }),
				"Failed",
			),
		).toBe("Import is locked");
	});

	test("falls back when there is no usable detail", () => {
		expect(apiErrorMessage(new Error("network"), "Failed")).toBe("Failed");
		expect(apiErrorMessage(withDetail([{ loc: [] }]), "Failed")).toBe(
			"Failed",
		);
		expect(apiErrorMessage(undefined, "Failed")).toBe("Failed");
	});
});

describe("errorDetail", () => {
	test("reads every detail shape through apiErrorMessage", () => {
		expect(errorDetail(withDetail("Refused"))).toBe("Refused");
		expect(
			errorDetail(
				withDetail([{ msg: "Field required" }, { msg: "Too long" }]),
			),
		).toBe("Field required. Too long");
		expect(
			errorDetail(withDetail({ code: "locked", message: "Locked" })),
		).toBe("Locked");
	});

	test("returns undefined when the response carries no detail", () => {
		expect(errorDetail(new Error("network"))).toBeUndefined();
		expect(errorDetail(withDetail({ code: "locked" }))).toBeUndefined();
	});
});
