import { describe, expect, test } from "vitest";
import {
	base64urlToBuffer,
	bufferToBase64url,
	toCreationOptions,
	toRequestOptions,
} from "@/lib/webauthn";

const bytes = (buffer: ArrayBuffer | BufferSource) =>
	Array.from(new Uint8Array(buffer as ArrayBuffer));

describe("webauthn conversions", () => {
	test("base64url text round trips through an ArrayBuffer", () => {
		const raw = new Uint8Array([251, 255, 0, 62, 63, 1]).buffer;
		const text = bufferToBase64url(raw);
		expect(text).not.toMatch(/[+/=]/);
		expect(bytes(base64urlToBuffer(text))).toEqual(bytes(raw));
	});

	test("sign-in options keep the server rpId and decode the allowed keys", () => {
		const options = toRequestOptions({
			challenge: "AAEC",
			rpId: "media.example.org",
			allowCredentials: [{ id: "-_8", type: "public-key" }],
		});
		expect(options.rpId).toBe("media.example.org");
		expect(bytes(options.challenge)).toEqual([0, 1, 2]);
		expect(bytes(options.allowCredentials![0].id)).toEqual([251, 255]);
	});

	test("registration options decode the keys to exclude", () => {
		const options = toCreationOptions({
			challenge: "AAEC",
			rp: { id: "kinora.test", name: "Kinora" },
			user: { id: "MQ", name: "alice", displayName: "alice" },
			pubKeyCredParams: [],
			excludeCredentials: [{ id: "AQI", type: "public-key" }],
		});
		expect(options.excludeCredentials![0].id).toBeInstanceOf(ArrayBuffer);
		expect(bytes(options.excludeCredentials![0].id)).toEqual([1, 2]);
		expect(bytes(options.user.id)).toEqual([49]);
	});
});
