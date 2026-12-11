import type { HealthReportKind } from "../api/libraryTieIns";

// The event a media element receives when its stream had a problem the file may cause. The
// player's file health reporting listens for it, see useFileHealthReports.
export const STREAM_PROBLEM_EVENT = "kinora:streamproblem";

export interface StreamProblem {
	kind: HealthReportKind;
	detail: string;
}

// The fields of an hls.js error the classification reads.
export interface HlsErrorData {
	fatal: boolean;
	type: string;
	details?: string;
	response?: { code?: number };
}

// Segments that could not be parsed or appended, segments the server failed to make, and
// decode errors hls.js could not recover from. Network errors and sessions that ended are
// left out, since the file does not cause them.
export function streamProblemOf(data: HlsErrorData): StreamProblem | null {
	const details = data.details ?? "";
	if (details === "fragParsingError" || details === "bufferAppendError")
		return { kind: "segment", detail: details };
	if (details === "fragLoadError") {
		const code = data.response?.code ?? 0;
		return code >= 500
			? { kind: "segment", detail: `${details} ${code}` }
			: null;
	}
	if (
		data.fatal &&
		data.type === "mediaError" &&
		details !== "bufferStalledError"
	)
		return { kind: "decode", detail: details || data.type };
	return null;
}

export function dispatchStreamProblem(
	media: HTMLMediaElement,
	problem: StreamProblem | null,
): void {
	if (!problem) return;
	media.dispatchEvent(
		new CustomEvent(STREAM_PROBLEM_EVENT, { detail: problem }),
	);
}
