import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, test, vi } from "vitest";

const SOURCE = readFileSync(
	path.resolve(__dirname, "../../public/sw-offline.js"),
	"utf8",
);

// Runs the service worker file with stand-ins for its globals and returns its message handler.
function startWorker(pages: Record<string, string>) {
	const kept: string[] = [];
	const handlers = new Map<string, (event: unknown) => void>();
	const fetchFile = vi.fn(async (url: string) => {
		const body = pages[url];
		return new Response(body ?? "", {
			status: body === undefined ? 404 : 200,
		});
	});
	const scope = {
		addEventListener: (type: string, handler: (event: unknown) => void) =>
			handlers.set(type, handler),
		location: { origin: "https://kinora.example" },
		registration: { scope: "https://kinora.example/" },
	};
	const caches = {
		open: async () => ({
			put: async (url: string) => {
				kept.push(url);
			},
		}),
	};
	new Function("self", "caches", "fetch", SOURCE)(scope, caches, fetchFile);
	const save = async () => {
		let work: Promise<unknown> = Promise.resolve();
		handlers.get("message")!({
			data: { type: "offline-shell" },
			waitUntil: (promise: Promise<unknown>) => {
				work = promise;
			},
		});
		await work;
	};
	return { save, kept };
}

const PAGE = `<link href="/_next/static/chunks/app.css"><script src="/_next/static/chunks/main-1.js"></script>
<script>self.__next_f.push([1,"static/chunks/lazy-2.js"])</script>`;

describe("keeping the downloads page", () => {
	test("stores every file it names, then the page itself", async () => {
		const worker = startWorker({
			"/offline": PAGE,
			"/_next/static/chunks/app.css":
				"@font-face{src:url(/_next/static/media/inter.woff2)}@font-face{src:url(../media/mono-s.p.woff2)}",
			"/_next/static/chunks/main-1.js": "1",
			"/_next/static/chunks/lazy-2.js": "2",
			"/_next/static/media/inter.woff2": "3",
			"/_next/static/media/mono-s.p.woff2": "4",
		});
		await worker.save();
		expect([...worker.kept].sort()).toEqual([
			"/_next/static/chunks/app.css",
			"/_next/static/chunks/lazy-2.js",
			"/_next/static/chunks/main-1.js",
			"/_next/static/media/inter.woff2",
			"/_next/static/media/mono-s.p.woff2",
			"/offline",
		]);
		expect(worker.kept.at(-1)).toBe("/offline");
	});

	test("keeps nothing when the page can't be loaded", async () => {
		const worker = startWorker({});
		await worker.save();
		expect(worker.kept).toEqual([]);
	});
});
