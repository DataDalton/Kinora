import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import QualityMenu, { qualityValue } from "@/components/player/QualityMenu";
import type { PlaybackSession } from "@/lib/api/playback";

const FIELD = "w-full";

function session(overrides: Partial<PlaybackSession> = {}): PlaybackSession {
	return {
		playSessionId: "s1",
		method: "transcode",
		reasons: [],
		streamType: "hls",
		streamUrl: "/stream/s1/master.m3u8?t=tok",
		duration: 600,
		startPosition: 0,
		media: {
			mediaType: "movie",
			mediaId: 1,
			title: "Film",
			subtitle: null,
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "hevc", width: 3840, height: 2160, hdrType: "HDR10" },
		audioTracks: [],
		subtitleTracks: [],
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: null,
		quality: {
			source: {
				width: 3840,
				height: 2160,
				bitrate: 42_000_000,
				hdrType: "HDR10",
				dolbyVisionProfile: null,
			},
			cap: {
				maxHeight: 1080,
				maxBitrate: 12_000_000,
				source: "remote",
				reasons: ["Kim plays at most 1080p away from home."],
			},
			remote: true,
			rungs: [
				{ name: "v", height: 1080, bitrate: 7_000_000 },
				{ name: "r1", height: 720, bitrate: 3_000_000 },
			],
			toneMap: true,
			toneMapMethod: "hable",
			dolbyVisionReshape: false,
		},
		...overrides,
	};
}

const ADAPTIVE = {
	levels: [
		{ index: 0, height: 720, bitrate: 3_200_000 },
		{ index: 1, height: 1080, bitrate: 7_200_000 },
	],
	currentLevel: 0,
	pinnedLevel: null,
};

describe("quality menu", () => {
	test("offers automatic and each rung beside the restart choices", () => {
		const onLevelChange = vi.fn();
		const onQualityChange = vi.fn();
		render(
			<QualityMenu
				session={session()}
				maxHeight={undefined}
				hdrMode={undefined}
				adaptive={ADAPTIVE}
				fieldClass={FIELD}
				onQualityChange={onQualityChange}
				onLevelChange={onLevelChange}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Quality" }));
		const options = screen.getAllByRole("option").map((o) => o.textContent);
		expect(options.slice(0, 3)).toEqual([
			"AutomaticFollows the connection's speed",
			"1080p7.2 Mbps",
			"720p3.2 Mbps",
		]);
		expect(options).toContain("Original2160p source");
		expect(options).toContain("720pStarts a new stream at this size");
		fireEvent.click(screen.getAllByRole("option", { name: /^720p/ })[0]);
		expect(onLevelChange).toHaveBeenCalledWith(0);
		fireEvent.click(screen.getByRole("button", { name: "Quality" }));
		fireEvent.click(screen.getByRole("option", { name: /^480p/ }));
		expect(onQualityChange).toHaveBeenCalledWith(480);
	});

	test("shows the source, the cap with its reason and the rung playing", () => {
		render(
			<QualityMenu
				session={session()}
				maxHeight={undefined}
				hdrMode={undefined}
				adaptive={ADAPTIVE}
				fieldClass={FIELD}
				onQualityChange={() => {}}
				onLevelChange={() => {}}
			/>,
		);
		expect(screen.getByText("3840x2160 · HDR10 · 42.0 Mbps")).toBeTruthy();
		expect(screen.getByText("1080p · 12.0 Mbps")).toBeTruthy();
		expect(
			screen.getByText("Kim plays at most 1080p away from home."),
		).toBeTruthy();
		expect(
			screen.getByText("720p · 3.2 Mbps · Chosen by bandwidth"),
		).toBeTruthy();
		expect(
			screen.getByText("To standard dynamic range · Hable"),
		).toBeTruthy();
	});

	test("an hdr source offers the hdr modes for this session", () => {
		const onHdrModeChange = vi.fn();
		const props = {
			session: session(),
			maxHeight: undefined,
			fieldClass: FIELD,
			onQualityChange: () => {},
			onHdrModeChange,
		};
		const { rerender } = render(
			<QualityMenu {...props} hdrMode={undefined} />,
		);
		fireEvent.click(screen.getByRole("button", { name: "HDR" }));
		fireEvent.click(
			screen.getByRole("option", { name: "Standard dynamic range" }),
		);
		expect(onHdrModeChange).toHaveBeenCalledWith("alwaysSdr");
		rerender(<QualityMenu {...props} hdrMode="alwaysSdr" />);
		fireEvent.click(screen.getByRole("button", { name: "HDR" }));
		fireEvent.click(
			screen.getByRole("option", { name: "As the profile sets it" }),
		);
		expect(onHdrModeChange).toHaveBeenLastCalledWith(null);
	});

	test("the selected value follows the pinned rung or the height cap", () => {
		expect(qualityValue(undefined, ADAPTIVE)).toBe("auto");
		expect(qualityValue(undefined, { ...ADAPTIVE, pinnedLevel: 1 })).toBe(
			"level:1",
		);
		expect(qualityValue(720, null)).toBe("height:720");
		expect(qualityValue(undefined, null)).toBe("original");
	});
});
