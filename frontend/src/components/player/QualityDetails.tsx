"use client";

import type { PlaybackQuality } from "@/lib/api/playback";
import type { StreamLevel } from "@/lib/playback/attachStream";

const TONE_MAP_LABELS: Record<string, string> = {
	"bt.2390": "BT.2390",
	"bt.2446a": "BT.2446 method A",
	spline: "Spline",
	hable: "Hable",
	mobius: "Mobius",
	reinhard: "Reinhard",
};
const HDR_LABELS: Record<string, string> = {
	HDR10: "HDR10",
	"HDR10+": "HDR10+",
	HLG: "HLG",
	DV: "Dolby Vision",
};

// The name of a tone mapping curve, such as "BT.2390".
export function toneMapLabel(method: string | null | undefined): string | null {
	if (!method) return null;
	return TONE_MAP_LABELS[method] ?? method;
}

// The name of an HDR type, with the Dolby Vision profile when there is one. Null for SDR.
export function hdrLabel(
	hdrType: string | null | undefined,
	dolbyVisionProfile?: number | null,
): string | null {
	if (!hdrType || hdrType === "SDR") return null;
	if (dolbyVisionProfile) return `Dolby Vision profile ${dolbyVisionProfile}`;
	return HDR_LABELS[hdrType] ?? hdrType;
}

export function bitrateLabel(
	bitrate: number | null | undefined,
): string | null {
	if (!bitrate) return null;
	return bitrate >= 1_000_000
		? `${(bitrate / 1_000_000).toFixed(1)} Mbps`
		: `${Math.round(bitrate / 1000)} kbps`;
}

export function heightLabel(height: number | null | undefined): string | null {
	if (!height) return null;
	return height >= 2000 ? "4K" : `${height}p`;
}

function joined(parts: Array<string | null | undefined>): string {
	return parts.filter(Boolean).join(" · ");
}

// The variant playing now, from hls.js when it reports one, else the session's own output.
export function playingRung(
	quality: PlaybackQuality,
	levels: StreamLevel[] | null | undefined,
	currentLevel: number | null | undefined,
): { height: number | null; bitrate: number | null } | null {
	const level =
		levels && currentLevel !== null && currentLevel !== undefined
			? levels.find((entry) => entry.index === currentLevel)
			: undefined;
	if (level) return { height: level.height, bitrate: level.bitrate };
	return quality.rungs[0] ?? null;
}

function Line({ label, value }: { label: string; value: string | null }) {
	if (!value) return null;
	return (
		<div className="flex justify-between gap-4 py-1.5 text-sm">
			<span className="text-muted-foreground">{label}</span>
			<span className="text-right">{value}</span>
		</div>
	);
}

// The source, the quality cap in force and why, the variant playing and how HDR is converted.
export default function QualityDetails({
	quality,
	levels,
	currentLevel,
	pinned = false,
}: {
	quality: PlaybackQuality;
	levels?: StreamLevel[] | null;
	currentLevel?: number | null;
	pinned?: boolean;
}) {
	const source = quality.source;
	const hdr =
		source.hdrType && source.hdrType !== "SDR"
			? source.dolbyVisionProfile
				? `Dolby Vision profile ${source.dolbyVisionProfile}`
				: (HDR_LABELS[source.hdrType] ?? source.hdrType)
			: null;
	const playing = playingRung(quality, levels, currentLevel);
	const adaptive = (levels?.length ?? 0) > 1;
	const cap = quality.cap;
	const toneMapping = quality.toneMap
		? joined([
				"To standard dynamic range",
				quality.toneMapMethod
					? (TONE_MAP_LABELS[quality.toneMapMethod] ??
						quality.toneMapMethod)
					: null,
			])
		: null;
	return (
		<div className="divide-y divide-border">
			<Line
				label="Source"
				value={joined([
					source.width && source.height
						? `${source.width}x${source.height}`
						: null,
					hdr,
					bitrateLabel(source.bitrate),
				])}
			/>
			<Line
				label="Limit"
				value={
					cap
						? joined([
								heightLabel(cap.maxHeight),
								bitrateLabel(cap.maxBitrate),
							])
						: null
				}
			/>
			{cap && cap.reasons.length > 0 && (
				<ul className="py-1.5 space-y-1 text-sm text-muted-foreground list-disc pl-5">
					{cap.reasons.map((reason) => (
						<li key={reason}>{reason}</li>
					))}
				</ul>
			)}
			<Line
				label="Playing"
				value={
					playing
						? joined([
								heightLabel(playing.height),
								bitrateLabel(playing.bitrate),
								adaptive
									? pinned
										? "Picked"
										: "Chosen by bandwidth"
									: null,
							])
						: null
				}
			/>
			<Line label="Tone mapping" value={toneMapping} />
			<Line
				label="Dolby Vision"
				value={
					quality.dolbyVisionReshape
						? "Colors read from its metadata while converting"
						: null
				}
			/>
			<Line
				label="Network"
				value={quality.remote ? "Away from home" : null}
			/>
		</div>
	);
}
