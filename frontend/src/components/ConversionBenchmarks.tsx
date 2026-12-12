"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Gauge, Loader2, Play } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import SelectDropdown from "@/components/SelectDropdown";
import {
	benchmarksQueryKey,
	formatRunDate,
	hardwareSummary,
	targetLabels,
	useBenchmarks,
	type BenchmarkRun,
} from "@/lib/conversionBenchmarks";

type Where = "both" | "stream" | "transcode";

const groupLabels: Record<string, string> = {
	decode: "Decode",
	video: "Encode",
	tonemap: "Tone map",
	audio: "Audio",
};

const headerCell =
	"px-4 py-2 text-left text-xs font-medium text-muted-foreground uppercase";
const cell = "px-4 py-3 text-sm";

function viewers(run: BenchmarkRun): string {
	return (
		run.capacity
			.map(
				(entry) =>
					`${entry.label} ${entry.streams}${entry.atLeast ? "+" : ""}`,
			)
			.join(", ") || "No capacity test"
	);
}

function CapacityTable({ run }: { run: BenchmarkRun }) {
	if (!run.capacity.length) return null;
	return (
		<div className="overflow-x-auto mb-4">
			<table className="stack-table w-full">
				<thead className="bg-accent/50">
					<tr>
						<th className={headerCell}>Kind</th>
						<th className={headerCell}>Encoder</th>
						<th className={headerCell}>Viewers at once</th>
						<th className={headerCell}>
							Slowest stream at that load
						</th>
					</tr>
				</thead>
				<tbody className="divide-y divide-border">
					{run.capacity.map((entry) => {
						const held = entry.trials.find(
							(trial) => trial.streams === entry.streams,
						);
						return (
							<tr key={entry.kind}>
								<td className={cell}>{entry.label}</td>
								<td className={`${cell} font-mono`}>
									{entry.encoder}
								</td>
								<td className={`${cell} font-semibold`}>
									{entry.streams}
									{entry.atLeast ? " or more" : ""}
								</td>
								<td className={cell}>
									{held
										? `${held.minSpeed}x real time`
										: "None held"}
								</td>
							</tr>
						);
					})}
				</tbody>
			</table>
		</div>
	);
}

function TestTable({ run }: { run: BenchmarkRun }) {
	if (!run.tests.length) return null;
	return (
		<div className="overflow-x-auto">
			<table className="stack-table w-full">
				<thead className="bg-accent/50">
					<tr>
						<th className={headerCell}>Test</th>
						<th className={headerCell}>Detail</th>
						<th className={headerCell}>Encoder</th>
						<th className={headerCell}>fps</th>
						<th className={headerCell}>Real time</th>
					</tr>
				</thead>
				<tbody className="divide-y divide-border">
					{run.tests.map((test, index) => (
						<tr
							key={`${test.name}-${test.detail}-${test.encoder}-${index}`}
						>
							<td className={cell}>
								<span className="text-muted-foreground">
									{groupLabels[test.group] ?? test.group}{" "}
								</span>
								{test.name}
							</td>
							<td className={cell}>{test.detail}</td>
							<td className={`${cell} font-mono`}>
								{test.encoder ?? ""}
							</td>
							<td className={cell}>{test.fps ?? ""}</td>
							<td className={cell}>
								{test.error ? (
									<span className="text-destructive">
										{test.error}
									</span>
								) : (
									`${test.realtime}x`
								)}
							</td>
						</tr>
					))}
				</tbody>
			</table>
		</div>
	);
}

function RunDetails({ run }: { run: BenchmarkRun }) {
	if (run.status === "failed") {
		return (
			<p className="text-sm text-destructive">
				{run.error ?? "The run failed."}
			</p>
		);
	}
	return (
		<div>
			<p className="text-sm text-muted-foreground mb-3">
				{hardwareSummary(run)}. ffmpeg {run.ffmpegVersion}. Each viewer
				needs {run.realtimeNeeded ?? 1.1}x real time.
			</p>
			<CapacityTable run={run} />
			<TestTable run={run} />
		</div>
	);
}

// Runs the conversion benchmark where conversions run and shows the results with the
// runs before them.
export default function ConversionBenchmarks({ canRun }: { canRun: boolean }) {
	const queryClient = useQueryClient();
	const [where, setWhere] = useState<Where>("both");
	const [expanded, setExpanded] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const { data, isPending } = useBenchmarks();
	const active = data?.active ?? [];
	const history = data?.history ?? [];

	const runMutation = useMutation({
		mutationFn: async () => {
			const targets =
				where === "both" ? ["stream", "transcode"] : [where];
			await api.post("/transcoding/benchmarks", { targets });
		},
		onSuccess: () => {
			setError(null);
			queryClient.invalidateQueries({ queryKey: benchmarksQueryKey });
		},
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "The benchmark could not start")),
	});

	const latest = (["stream", "transcode"] as const)
		.map((target) =>
			history.find(
				(run) => run.target === target && run.status !== "failed",
			),
		)
		.filter((run): run is BenchmarkRun => Boolean(run));

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<Gauge className="w-4 h-4" />
				Benchmarks
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				Measures decoding, resizing, encoding, HDR tone mapping and
				audio conversion on generated clips, then how many viewers each
				kind of conversion serves at once in real time. Playback runs it
				in the stream service and batch jobs in the transcode worker. It
				takes a few minutes and uses the whole machine, so playback can
				stutter while it runs.
			</p>
			{canRun && (
				<div className="flex flex-wrap items-center gap-2 mb-3">
					<div className="w-56">
						<SelectDropdown<Where>
							value={where}
							onChange={setWhere}
							ariaLabel="Where to run the benchmark"
							options={[
								{
									value: "both",
									label: "Playback and batch jobs",
								},
								{ value: "stream", label: "Playback" },
								{ value: "transcode", label: "Batch jobs" },
							]}
						/>
					</div>
					<button
						onClick={() => runMutation.mutate()}
						disabled={runMutation.isPending || active.length > 0}
						className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed"
					>
						{runMutation.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<Play className="w-4 h-4" />
						)}
						Run benchmark
					</button>
				</div>
			)}
			{error && <p className="text-sm text-destructive mb-3">{error}</p>}
			{active.map((state) => (
				<div key={state.runId} className="mb-3">
					<div className="flex justify-between text-sm mb-1">
						<span className="flex items-center gap-2">
							<Loader2 className="w-4 h-4 animate-spin" />
							{targetLabels[state.target]}: {state.progress}
						</span>
						<span>{Math.round(state.fraction * 100)}%</span>
					</div>
					<div className="w-full bg-secondary rounded-full h-2 overflow-hidden">
						<div
							className="bg-primary h-2 rounded-full transition-all duration-300"
							style={{
								width: `${Math.round(state.fraction * 100)}%`,
							}}
						/>
					</div>
				</div>
			))}
			{isPending ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : history.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					No benchmark has run yet.
				</p>
			) : (
				<>
					{latest.map((run) => (
						<div
							key={run.runId}
							className="mb-4 p-4 rounded-lg border border-border bg-background"
						>
							<h4 className="font-medium mb-1">
								{targetLabels[run.target]},{" "}
								{formatRunDate(run.finishedAt)}
							</h4>
							<RunDetails run={run} />
						</div>
					))}
					<h4 className="text-sm font-medium text-muted-foreground mb-2">
						History
					</h4>
					<ul className="divide-y divide-border rounded-lg border border-border bg-background">
						{history.map((run) => (
							<li key={run.runId}>
								<button
									onClick={() =>
										setExpanded(
											expanded === run.runId
												? null
												: run.runId,
										)
									}
									className="w-full px-4 py-3 text-left text-sm flex items-center justify-between gap-2 cursor-pointer hover:bg-accent/30 transition"
								>
									<span>
										<span className="font-medium">
											{formatRunDate(
												run.finishedAt ?? run.startedAt,
											)}
										</span>{" "}
										<span className="text-muted-foreground">
											{targetLabels[run.target]}.{" "}
											{run.status === "failed"
												? "Failed."
												: `ffmpeg ${run.ffmpegVersion}. ${hardwareSummary(run)}. ${viewers(run)}.`}
										</span>
									</span>
									{expanded === run.runId ? (
										<ChevronUp className="w-4 h-4 flex-shrink-0" />
									) : (
										<ChevronDown className="w-4 h-4 flex-shrink-0" />
									)}
								</button>
								{expanded === run.runId && (
									<div className="px-4 pb-4">
										<RunDetails run={run} />
									</div>
								)}
							</li>
						))}
					</ul>
				</>
			)}
		</div>
	);
}
