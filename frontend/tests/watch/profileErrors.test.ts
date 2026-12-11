import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, test } from "vitest";
import { describeProfileError } from "@/lib/api/watch";

function failure(status: number, data: unknown = {}): AxiosError {
	return new AxiosError("failed", "ERR_BAD_REQUEST", undefined, undefined, {
		status,
		statusText: "",
		headers: {},
		config: { headers: new AxiosHeaders() },
		data,
	});
}

describe("describeProfileError", () => {
	test("an expired sign-in is not reported as a wrong PIN", () => {
		expect(describeProfileError(failure(401))).toBe(
			"Your sign-in has expired. Sign in again.",
		);
	});

	test("a refusal shows the server's reason", () => {
		expect(
			describeProfileError(
				failure(403, {
					detail: "Kids profiles cannot manage profiles.",
				}),
			),
		).toBe("Kids profiles cannot manage profiles.");
		expect(describeProfileError(failure(403))).toBe("That PIN is wrong.");
	});
});
