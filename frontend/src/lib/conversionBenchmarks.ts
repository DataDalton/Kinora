// Shapes of the hardware each converting service tested, shown on the transcoding page's
// Hardware tab, and of the benchmark runs and the conversion limit they give, shown in
// the Streaming settings.
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export interface PipelineHardware {
	kind: "nvidia" | "intel" | "amd" | "cpu";
	device: string | null;
	encoders: string[];
	decoders: string[];
	filters: string[];
	toneMapFilter: string | null;
	notes: string[];
	encoderSessionLimit?: number | null;
	host?: string;
}

export interface PipelineHardwareResponse {
	stream: PipelineHardware | null;
	transcode: PipelineHardware | null;
}

export interface BenchmarkTest {
	group: "decode" | "video" | "tonemap" | "audio";
	name: string;
	detail: string;
	encoder: string | null;
	seconds: number;
	wallSeconds: number;
	fps: number | null;
	realtime: number | null;
	error: string | null;
}

export interface BenchmarkTrial {
	streams: number;
	minSpeed: number;
	totalSpeed: number;
	gpuEncodes: number;
	error: string | null;
}

export interface BenchmarkCapacity {
	kind: "video1080" | "hdr4k" | "audio";
	label: string;
	streams: number;
	atLeast: boolean;
	encoder: string;
	trials: BenchmarkTrial[];
}

export interface BenchmarkRun {
	runId: string;
	target: "stream" | "transcode";
	host?: string;
	startedAt: string | null;
	finishedAt?: string | null;
	ffmpegVersion?: string;
	cpu?: { model: string; threads: number };
	gpu?: string | null;
	hardware?: PipelineHardware;
	realtimeNeeded?: number;
	tests: BenchmarkTest[];
	capacity: BenchmarkCapacity[];
	status?: "done" | "failed";
	error?: string | null;
}

export interface BenchmarkState {
	runId: string;
	target: "stream" | "transcode";
	status: "queued" | "running" | "done" | "failed";
	progress: string;
	fraction: number;
}

export interface ConversionLimit {
	setting: string;
	automatic: boolean;
	streams: number;
	weights: Record<string, number>;
	benchmarkRunId: string | null;
	measuredAt: string | null;
}

export interface BenchmarksResponse {
	active: BenchmarkState[];
	history: BenchmarkRun[];
	limit: ConversionLimit;
}

export const benchmarksQueryKey = ["transcoding-benchmarks"];

// Benchmark runs and the limit, polled while a run is in progress.
export function useBenchmarks() {
	return useQuery<BenchmarksResponse>({
		queryKey: benchmarksQueryKey,
		queryFn: async () => (await api.get("/transcoding/benchmarks")).data,
		refetchInterval: (query) =>
			query.state.data?.active?.length ? 2000 : false,
	});
}

export const targetLabels: Record<string, string> = {
	stream: "Playback",
	transcode: "Batch jobs",
};

export const codecLabels: Record<string, string> = {
	h264: "H.264",
	hevc: "HEVC",
	av1: "AV1",
	vp9: "VP9",
};

export function formatRunDate(value: string | null | undefined): string {
	if (!value) return "Unknown date";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function hardwareSummary(run: BenchmarkRun): string {
	const parts = [];
	if (run.gpu) parts.push(run.gpu);
	if (run.cpu) parts.push(`${run.cpu.model}, ${run.cpu.threads} threads`);
	return parts.join(" with ") || "Unknown hardware";
}
