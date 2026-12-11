import { describe, expect, test } from "vitest";
import { NextRequest } from "next/server";
import { safeNextPath } from "@/app/login/page";
import { proxy } from "@/proxy";

describe("returning to the requested page after sign-in", () => {
	test("a signed-out visitor keeps the page and its query in next", () => {
		const response = proxy(
			new NextRequest("https://kinora.test/link?code=ABCD2345"),
		);
		const location = new URL(response.headers.get("location") ?? "");
		expect(location.pathname).toBe("/login");
		expect(location.searchParams.get("next")).toBe("/link?code=ABCD2345");
	});

	test("the home page needs no next", () => {
		const response = proxy(new NextRequest("https://kinora.test/"));
		const location = new URL(response.headers.get("location") ?? "");
		expect(location.search).toBe("");
	});

	test.each([
		["/link?code=ABCD2345", "/link?code=ABCD2345"],
		["/movies/5", "/movies/5"],
		[null, "/"],
		["", "/"],
		["https://evil.example/", "/"],
		["//evil.example/", "/"],
		[String.raw`/\evil.example`, "/"],
		["/login?next=/x", "/"],
	])("next %s opens %s", (value, expected) => {
		expect(safeNextPath(value)).toBe(expected);
	});
});
