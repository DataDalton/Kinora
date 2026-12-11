import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

// With cacheComponents on, a page that reads URL data through useParams or useSearchParams
// outside a Suspense boundary fails the production build. A page passes when a loading.tsx in
// its folder or an ancestor wraps it, or when its default export renders <Suspense> around a
// component that calls the hook and calls no such hook itself.

const appRoot = path.resolve(__dirname, "../../src/app");
const urlHook = /\b(useParams|useSearchParams)\s*\(/;

function pageFiles(folder: string): string[] {
	const found: string[] = [];
	for (const entry of readdirSync(folder)) {
		const full = path.join(folder, entry);
		if (statSync(full).isDirectory()) found.push(...pageFiles(full));
		else if (entry === "page.tsx") found.push(full);
	}
	return found;
}

function hasLoadingBoundary(pageFile: string): boolean {
	let folder = path.dirname(pageFile);
	while (folder.startsWith(appRoot)) {
		if (existsSync(path.join(folder, "loading.tsx"))) return true;
		if (folder === appRoot) break;
		folder = path.dirname(folder);
	}
	return false;
}

// The body of the default exported function, found by matching braces from its opening one.
function defaultExportBody(source: string): string | null {
	const start = source.search(/export default function\s+\w*\s*\(/);
	if (start < 0) return null;
	const open = source.indexOf("{", source.indexOf(")", start));
	let depth = 0;
	for (let index = open; index < source.length; index++) {
		if (source[index] === "{") depth++;
		else if (source[index] === "}") {
			depth--;
			if (depth === 0) return source.slice(open, index + 1);
		}
	}
	return null;
}

describe("dynamic route pages", () => {
	const pages = pageFiles(appRoot).filter((file) =>
		urlHook.test(readFileSync(file, "utf8")),
	);

	it("finds the pages that read URL data", () => {
		expect(
			pages.some((file) => file.includes(path.join("clip", "[token]"))),
		).toBe(true);
	});

	it.each(pages.map((file) => [path.relative(appRoot, file), file]))(
		"%s reads URL data inside a Suspense boundary",
		(_name, file) => {
			if (hasLoadingBoundary(file)) return;
			const body = defaultExportBody(readFileSync(file, "utf8"));
			expect(body).not.toBeNull();
			expect(body).toContain("<Suspense");
			expect(urlHook.test(body ?? "")).toBe(false);
		},
	);
});
