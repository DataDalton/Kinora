import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Component tests run in jsdom with the same @ alias as the Next build.
export default defineConfig({
	resolve: {
		alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
	},
	test: {
		environment: "jsdom",
		include: ["tests/**/*.test.{ts,tsx}"],
		setupFiles: ["tests/setup.ts"],
		restoreMocks: true,
	},
});
