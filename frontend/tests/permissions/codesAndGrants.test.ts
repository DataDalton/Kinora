import { describe, expect, test } from "vitest";
import {
	isCompleteTwoFactorCode,
	normalizeTwoFactorInput,
} from "@/lib/twoFactorCode";
import {
	grantedPermissions,
	type PermissionDefinition,
} from "@/lib/permissionGrants";

// Lengths the login response would carry. Unusual values so a pass cannot come from constants in the frontend.
const LENGTHS = { totpCodeLength: 7, backupCodeLength: 9 };

describe("two factor code input", () => {
	test("keeps backup code letters and uppercases them", () => {
		expect(normalizeTwoFactorInput("ab12-cd34 e", LENGTHS)).toBe(
			"AB12CD34E",
		);
	});

	test("caps the input at the longer code form", () => {
		expect(normalizeTwoFactorInput("0123456789ABCDEF", LENGTHS)).toBe(
			"012345678",
		);
	});

	test("accepts a digit code of the authenticator length or any code of the backup length", () => {
		expect(isCompleteTwoFactorCode("1234567", LENGTHS)).toBe(true);
		expect(isCompleteTwoFactorCode("123456A", LENGTHS)).toBe(false);
		expect(isCompleteTwoFactorCode("ABCDEF012", LENGTHS)).toBe(true);
		expect(isCompleteTwoFactorCode("123456", LENGTHS)).toBe(false);
	});
});

describe("group editor grants", () => {
	const definitions: PermissionDefinition[] = [
		{
			name: "movies.manage",
			displayName: "Manage Movies",
			category: "movies",
			implies: ["movies.download", "movies.view"],
		},
		{
			name: "movies.view",
			displayName: "View Movies",
			category: "movies",
			implies: [],
		},
		{
			name: "movies.request",
			displayName: "Request Movies",
			category: "movies",
			implies: ["movies.view"],
		},
	];

	test("shows implied permissions as granted and adds nothing the backend does not imply", () => {
		const granted = grantedPermissions(["movies.manage"], definitions);
		expect([...granted].sort()).toEqual([
			"movies.download",
			"movies.manage",
			"movies.view",
		]);
		expect(granted.has("movies.request")).toBe(false);
	});
});
