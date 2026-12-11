import { describe, expect, test } from "vitest";
import { plainCueText } from "@/components/player/SecondSubtitle";

describe("second subtitle text", () => {
	test("drops tags and reads character references", () => {
		expect(plainCueText("<i>Tom &amp; Jerry</i> &lt;3")).toBe(
			"Tom & Jerry <3",
		);
	});

	test("leaves other ampersands as they are", () => {
		expect(plainCueText("R&D &copy;")).toBe("R&D &copy;");
	});
});
