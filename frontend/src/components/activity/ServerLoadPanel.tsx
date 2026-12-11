"use client";

import dynamic from "next/dynamic";
import {
	Cpu,
	Gauge,
	HardDrive,
	Loader2,
	MemoryStick,
	MonitorPlay,
	Network,
	type LucideIcon,
} from "lucide-react";
import { formatBytes } from "@/lib/format";
import {
	formatBitrate,
	LOAD_WINDOW_SECONDS,
	percentLabel,
	type HostSummary,
	type LoadPoint,
} from "@/lib/playbackActivity";
import {
	LOAD_CHART_HEIGHT,
	SERIES_COLORS,
	type LoadSeries,
} from "./loadSeries";

// The charts library is large, so its code loads after the page and a box of the chart's
// height holds the place until then.
const LoadChart = dynamic(() => import("./LoadChart"), {
	ssr: false,
	loading: () => <div style={{ height: LOAD_CHART_HEIGHT }} />,
});

// Chart cards fit side by side as the page widens, one per row on a phone.
const CHART_GRID_STYLE = {
	gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 22rem), 1fr))",
};

export function memoryPercent(
	used: number | null | undefined,
	total: number | null | undefined,
): number | null {
	return total && used !== null && used !== undefined
		? (100 * used) / total
		: null;
}

function Meter({
	label,
	value,
	detail,
}: {
	label: string;
	value: number | null | undefined;
	detail?: string;
}) {
	const width = Math.max(0, Math.min(100, value ?? 0));
	return (
		<div>
			<div className="flex justify-between text-xs text-muted-foreground mb-1">
				<span>{label}</span>
				<span>{detail ?? percentLabel(value)}</span>
			</div>
			<div className="w-full bg-secondary rounded-full h-2">
				<div
					className="bg-primary h-2 rounded-full transition-all"
					style={{ width: `${width}%` }}
				/>
			</div>
		</div>
	);
}

// The legend of a chart with more than one series, each name beside its colour.
function Legend({ series }: { series: LoadSeries[] }) {
	if (series.length < 2) return null;
	return (
		<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
			{series.map((item, index) => (
				<span key={item.key} className="flex items-center gap-1">
					<span
						className="w-2 h-2 rounded-full"
						style={{ backgroundColor: SERIES_COLORS[index] }}
					/>
					{item.label}
				</span>
			))}
		</div>
	);
}

function ChartCard({
	icon: Icon,
	title,
	current,
	series,
	children,
}: {
	icon: LucideIcon;
	title: string;
	current: string;
	series: LoadSeries[];
	children: React.ReactNode;
}) {
	return (
		<div className="rounded-lg border border-border bg-background/40 p-4 space-y-3 min-w-0">
			<div className="flex items-start justify-between gap-3">
				<div className="flex items-center gap-2 font-medium">
					<Icon className="w-4 h-4 text-primary" />
					{title}
				</div>
				<span className="text-lg font-bold">{current}</span>
			</div>
			<Legend series={series} />
			{children}
		</div>
	);
}

const PERCENT_FORMAT = (value: number | null | undefined) =>
	percentLabel(value);
const NETWORK_FORMAT = (value: number | null | undefined) =>
	value ? formatBitrate(value * 8) : "0";

const CPU_SERIES: LoadSeries[] = [{ key: "cpu", label: "CPU" }];
const GPU_SERIES: LoadSeries[] = [
	{ key: "gpu", label: "GPU" },
	{ key: "encoder", label: "Encoder" },
	{ key: "decoder", label: "Decoder" },
];
const MEMORY_SERIES: LoadSeries[] = [{ key: "memory", label: "Memory" }];
const NETWORK_SERIES: LoadSeries[] = [
	{ key: "networkBytesPerSecond", label: "Sent" },
];

// The host load as charts over the last minutes, the current per core and GPU figures, and
// the encoder, conversion and stream cache capacity.
export default function ServerLoadPanel({
	host,
	points,
	networkBytesPerSecond,
	playerCount,
}: {
	host: HostSummary;
	points: LoadPoint[];
	networkBytesPerSecond: number | null;
	// Play sessions the network figure is sent to.
	playerCount: number;
}) {
	const load = host.load;
	const memory = load?.memory;
	const slotLimit = host.encoderSlots.limit;
	const cache = host.cache;
	const gpus = load?.gpus ?? [];
	const firstGpu = gpus[0];
	return (
		<section className="bg-card text-card-foreground rounded-lg shadow border border-border p-4 sm:p-6">
			<div className="flex flex-wrap items-center justify-between gap-3 mb-4">
				<h2 className="text-xl font-bold flex items-center gap-2">
					<Gauge className="w-5 h-5 text-primary" />
					Server load
				</h2>
				<span className="text-sm text-muted-foreground">
					Last {LOAD_WINDOW_SECONDS / 60} minutes while this page is
					open
				</span>
			</div>
			{!load && (
				<p className="text-sm text-muted-foreground mb-4 flex items-center gap-2">
					<Loader2 className="w-4 h-4 animate-spin" />
					Waiting for the first reading from the stream service.
				</p>
			)}
			<div className="grid gap-4" style={CHART_GRID_STYLE}>
				<ChartCard
					icon={Cpu}
					title={`CPU${load ? `, ${load.cpu.cores ?? load.cpu.perCore.length} cores` : ""}`}
					current={percentLabel(load?.cpu.percent)}
					series={CPU_SERIES}
				>
					<LoadChart
						points={points}
						series={CPU_SERIES}
						format={PERCENT_FORMAT}
						maxValue={100}
					/>
					{load && load.cpu.perCore.length > 0 && (
						<div
							className="flex items-end gap-px h-10"
							title="Use of each core"
						>
							{load.cpu.perCore.map((value, index) => (
								<div
									key={index}
									className="flex-1 bg-secondary rounded h-full flex items-end"
									title={`Core ${index}: ${percentLabel(value)}`}
								>
									<div
										className="w-full bg-primary rounded"
										style={{
											height: `${Math.max(2, Math.min(100, value))}%`,
										}}
									/>
								</div>
							))}
						</div>
					)}
				</ChartCard>
				<ChartCard
					icon={MonitorPlay}
					title={firstGpu ? firstGpu.name : "GPU"}
					current={percentLabel(firstGpu?.utilization)}
					series={GPU_SERIES}
				>
					<LoadChart
						points={points}
						series={GPU_SERIES}
						format={PERCENT_FORMAT}
						maxValue={100}
					/>
					{load && gpus.length === 0 && (
						<p className="text-sm text-muted-foreground">
							No GPU reports its load to the stream service.
						</p>
					)}
					{gpus.map((gpu) => (
						<div key={gpu.index} className="space-y-2">
							{gpus.length > 1 && (
								<div className="text-sm font-medium">
									{gpu.name}
								</div>
							)}
							<div className="grid grid-cols-3 gap-3">
								<Meter label="GPU" value={gpu.utilization} />
								<Meter
									label="Encoder"
									value={gpu.encoderUtilization}
								/>
								<Meter
									label="Decoder"
									value={gpu.decoderUtilization}
								/>
							</div>
						</div>
					))}
				</ChartCard>
				<ChartCard
					icon={MemoryStick}
					title="Memory"
					current={percentLabel(
						memoryPercent(memory?.usedBytes, memory?.totalBytes),
					)}
					series={MEMORY_SERIES}
				>
					<LoadChart
						points={points}
						series={MEMORY_SERIES}
						format={PERCENT_FORMAT}
						maxValue={100}
					/>
					<Meter
						label="Memory"
						value={memoryPercent(
							memory?.usedBytes,
							memory?.totalBytes,
						)}
						detail={
							memory?.totalBytes
								? `${formatBytes(memory.usedBytes)} of ${formatBytes(memory.totalBytes)}`
								: "n/a"
						}
					/>
					{gpus.map((gpu) => (
						<Meter
							key={gpu.index}
							label={
								gpus.length > 1
									? `${gpu.name} memory`
									: "GPU memory"
							}
							value={memoryPercent(
								gpu.memoryUsedBytes,
								gpu.memoryTotalBytes,
							)}
							detail={
								gpu.memoryTotalBytes
									? `${formatBytes(gpu.memoryUsedBytes)} of ${formatBytes(gpu.memoryTotalBytes)}`
									: "n/a"
							}
						/>
					))}
				</ChartCard>
				<ChartCard
					icon={Network}
					title="Network out"
					current={
						networkBytesPerSecond !== null
							? formatBitrate(networkBytesPerSecond * 8)
							: "n/a"
					}
					series={NETWORK_SERIES}
				>
					<LoadChart
						points={points}
						series={NETWORK_SERIES}
						format={NETWORK_FORMAT}
						unitScale={8}
						axisWidth={72}
					/>
					<p className="text-xs text-muted-foreground">
						Everything the stream service sends to {playerCount}{" "}
						{playerCount === 1 ? "player" : "players"}, added
						together.
					</p>
				</ChartCard>
			</div>
			<div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-muted-foreground mt-4">
				<span className="flex items-center gap-1">
					<Cpu className="w-4 h-4" />
					GPU encoder slots {host.encoderSlots.used}
					{slotLimit ? ` of ${slotLimit}` : ", no limit"}
				</span>
				<span className="flex items-center gap-1">
					<MonitorPlay className="w-4 h-4" />
					Conversions {host.conversions.active}
					{host.conversions.limit
						? ` of ${host.conversions.limit}`
						: ", no limit"}
					{host.conversions.automatic ? " (automatic)" : ""}
				</span>
				<span className="flex items-center gap-1">
					<HardDrive className="w-4 h-4" />
					Stream cache{" "}
					{cache && cache.usedBytes !== null
						? `${formatBytes(cache.usedBytes)} of ${formatBytes(cache.maxBytes)}`
						: "not read yet"}
				</span>
			</div>
		</section>
	);
}
