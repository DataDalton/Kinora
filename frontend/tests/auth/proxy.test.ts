import { NextRequest } from "next/server";
import { describe, expect, test } from "vitest";
import { proxy } from "@/proxy";

function visit(path: string, signedIn: boolean) {
	const request = new NextRequest(new URL(path, "http://kinora.test"));
	if (signedIn) {
		request.cookies.set("access_token", "token");
	}
	const response = proxy(request);
	return response.headers.get("location");
}

describe("proxy", () => {
	test("lets a signed-out user finish OIDC sign-in", () => {
		expect(
			visit("/auth/oidc/callback?code=abc&state=xyz", false),
		).toBeNull();
	});

	test("lets a signed-in user finish OIDC account linking", () => {
		expect(
			visit("/auth/oidc/callback?code=abc&state=xyz", true),
		).toBeNull();
	});

	test("keeps the sign-in and setup pages open when signed out", () => {
		expect(visit("/login", false)).toBeNull();
		expect(visit("/register", false)).toBeNull();
	});

	test("sends a signed-in user away from the sign-in pages", () => {
		expect(visit("/login", true)).toBe("http://kinora.test/");
	});

	test("sends a signed-out user to the login page for anything else", () => {
		// The requested page rides along in next, so sign-in returns to it.
		expect(visit("/movies", false)).toBe(
			"http://kinora.test/login?next=%2Fmovies",
		);
		expect(visit("/auth/oidc", false)).toBe(
			"http://kinora.test/login?next=%2Fauth%2Foidc",
		);
		expect(visit("/loginx", false)).toBe(
			"http://kinora.test/login?next=%2Floginx",
		);
		expect(visit("/auth/oidc/callbackx", false)).toBe(
			"http://kinora.test/login?next=%2Fauth%2Foidc%2Fcallbackx",
		);
	});
});
