import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { describe, expect, test } from "vitest";

// React Compiler leaves out a component it cannot handle without failing the build, and that
// component then renders everything inside it on every update. These tests run the compiler
// over the components that update most and fail with its reason when one is left out.

const require = createRequire(import.meta.url);
const babel = require("@babel/core");
const { NodePath } = createRequire(require.resolve("@babel/core"))(
	"@babel/traverse",
);

// The plugin asks isLVal about default values in destructuring, which Babel 8 answers with
// false where Babel 7 answered true.
const isLVal = NodePath.prototype.isLVal;
NodePath.prototype.isLVal = function (options: unknown) {
	return (
		this.node?.type === "AssignmentPattern" || isLVal.call(this, options)
	);
};

interface CompilerEvent {
	kind: string;
	fnName?: string | null;
	detail?: { options?: { reason?: string }; reason?: string };
}

function compile(code: string, filename: string): CompilerEvent[] {
	const events: CompilerEvent[] = [];
	babel.transformSync(code, {
		filename,
		babelrc: false,
		configFile: false,
		parserOpts: { plugins: ["typescript", "jsx"] },
		plugins: [
			[
				require.resolve("babel-plugin-react-compiler"),
				{
					panicThreshold: "none",
					logger: {
						logEvent: (_: string | null, event: CompilerEvent) =>
							events.push(event),
					},
				},
			],
		],
	});
	return events;
}

function compileFile(path: string): CompilerEvent[] {
	const filename = resolve("src", path);
	return compile(readFileSync(filename, "utf8"), filename);
}

const reasonOf = (event: CompilerEvent) =>
	event.detail?.options?.reason ?? event.detail?.reason ?? event.kind;

const leftOut = (events: CompilerEvent[]) =>
	events.filter((event) => event.kind !== "CompileSuccess").map(reasonOf);

// The compiler of the production build handles conditions inside try and catch, which the
// plugin used here does not.
const ONLY_THE_PLUGIN = /^Support value blocks .* within a try\/catch/;

describe("React Compiler", () => {
	test.each([
		["components/player/VideoPlayer.tsx", "VideoPlayer"],
		["components/player/useSubtitles.ts", "useSubtitles"],
		["components/player/usePresence.ts", "useHeldValue"],
	])("compiles all of %s", (path, name) => {
		const events = compileFile(path);
		expect(leftOut(events)).toEqual([]);
		expect(events.map((event) => event.fnName)).toContain(name);
	});

	test.each([
		"components/player/MusicPlayerContext.tsx",
		"components/Navigation.tsx",
		"components/SeasonEpisodeList.tsx",
		"components/activity/ActivityHistory.tsx",
		"components/music/Listening.tsx",
		"components/music/TrackList.tsx",
		"components/remote/PlayOnButton.tsx",
		"components/watch/WatchBrowse.tsx",
		"components/watch/WatchCard.tsx",
		"components/watch/WatchRow.tsx",
		"app/downloads/page.tsx",
		"app/movies/page.tsx",
		"app/music/page.tsx",
		"app/transcoding/page.tsx",
	])("leaves nothing out of %s", (path) => {
		expect(
			leftOut(compileFile(path)).filter(
				(reason) => !ONLY_THE_PLUGIN.test(reason),
			),
		).toEqual([]);
	});

	test("reports a component it leaves out", () => {
		const code = `export function Panel({ save }) {
			const run = async () => {
				try { await save(); } finally { save(); }
			};
			return <button onClick={run} />;
		}`;
		expect(leftOut(compile(code, "panel.tsx"))).toHaveLength(1);
	});
});
