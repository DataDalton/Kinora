// Puts the subtitle renderer files that browsers load by URL into public/subtitle-renderers,
// where Next serves them as plain static files in development, in `next build` output and
// in the production image. Runs before `npm run dev` and `npm run build`.
//
// JASSUB's worker loads its wasm loader with import() of a runtime URL, which Turbopack
// replaces with a "module not found" stub when it bundles the worker. So the worker is
// bundled here into one ES module with rolldown, and the wasm builds, their loaders and
// the default font are copied beside it unchanged. libpgs starts its worker from a URL
// string, so its prebuilt worker is copied as well. Package locations come from Node
// resolution, so a workspace install and a plain install both work.
import { copyFileSync, mkdirSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "rolldown";

const require = createRequire(import.meta.url);
const frontendRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const targetRoot = join(frontendRoot, "public", "subtitle-renderers");

function packageDir(name) {
	return dirname(require.resolve(`${name}/package.json`));
}

const jassubDist = join(packageDir("jassub"), "dist");
const libpgsDist = join(packageDir("libpgs"), "dist");

rmSync(targetRoot, { recursive: true, force: true });

const copies = [
	[join(jassubDist, "wasm", "jassub-worker.js"), "jassub"],
	[join(jassubDist, "wasm", "jassub-worker.wasm"), "jassub"],
	[join(jassubDist, "wasm", "jassub-worker-modern.js"), "jassub"],
	[join(jassubDist, "wasm", "jassub-worker-modern.wasm"), "jassub"],
	[join(jassubDist, "default.woff2"), "jassub"],
	[join(libpgsDist, "libpgs.worker.js"), "libpgs"],
];
for (const [source, folder] of copies) {
	const targetDir = join(targetRoot, folder);
	mkdirSync(targetDir, { recursive: true });
	copyFileSync(source, join(targetDir, basename(source)));
}

await build({
	input: join(jassubDist, "worker", "worker.js"),
	platform: "browser",
	logLevel: "warn",
	output: {
		file: join(targetRoot, "jassub", "jassub-renderer-worker.js"),
		format: "esm",
		minify: true,
		// Inlines the modules the worker imports lazily, so it stays one file.
		codeSplitting: false,
	},
});

console.log(
	`Prepared ${copies.length + 1} subtitle renderer files in public/subtitle-renderers`,
);
