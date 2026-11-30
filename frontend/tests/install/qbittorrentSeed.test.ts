import { pbkdf2Sync } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, test } from "vitest";

// The install files live at the repository root. The backend tests run inside the backend
// container, which only mounts backend/, so the frontend suite checks them.
const COMPOSE_FILES = ["docker-compose.yml", "docker-compose.jellyfin.yml"];
// The login the bootstrap seeds and the backend first signs in with (QBITTORRENT_PASSWORD).
const SEEDED_PASSWORD = "adminadmin";
// qBittorrent stores the WebUI password as PBKDF2-SHA512 with this many iterations.
const PBKDF2_ITERATIONS = 100000;

function seededHash(file: string): { salt: Buffer; digest: Buffer } {
	const text = readFileSync(
		// Vitest runs from frontend/, one level below the repository root.
		resolve(process.cwd(), "..", file),
		"utf-8",
	);
	const match = text.match(/Password_PBKDF2="@ByteArray\(([^:]+):([^)]+)\)"/);
	if (!match) throw new Error(`${file} seeds no qBittorrent password`);
	return {
		salt: Buffer.from(match[1], "base64"),
		digest: Buffer.from(match[2], "base64"),
	};
}

describe("bundled qBittorrent seed", () => {
	test.each(COMPOSE_FILES)(
		"%s seeds a password hash that matches the login the backend uses",
		(file) => {
			const { salt, digest } = seededHash(file);
			expect(salt.length).toBe(16);
			expect(digest.length).toBe(64);
			const computed = pbkdf2Sync(
				SEEDED_PASSWORD,
				salt,
				PBKDF2_ITERATIONS,
				64,
				"sha512",
			);
			expect(computed.equals(digest)).toBe(true);
		},
	);
});
