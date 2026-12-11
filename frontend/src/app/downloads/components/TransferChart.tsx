"use client";

import {
	ResponsiveContainer,
	AreaChart,
	Area,
	XAxis,
	YAxis,
	Tooltip,
	CartesianGrid,
} from "recharts";
import type { TransferHistoryPoint } from "../../../types/downloads";
import { formatSpeed, speedAxis } from "@/lib/format";
import { TRANSFER_CHART_HEIGHT } from "./transferChartHeight";

const DL_COLOR = "#3b82f6"; // blue-500
const UL_COLOR = "#10b981"; // emerald-500
const AXIS_FONT_SIZE = 11;
// Space between a speed label and the axis line, which includes the tick mark.
const AXIS_LABEL_GAP = 10;
// Character width used when the browser cannot measure text, wide enough for digits.
const FALLBACK_CHAR_WIDTH = AXIS_FONT_SIZE * 0.7;

// The rendered width of the widest label in the page font, so the axis fits it on one line.
function widestLabel(labels: string[]): number {
	const canvas =
		typeof document === "undefined"
			? null
			: document.createElement("canvas");
	const context = canvas?.getContext("2d");
	if (!context) {
		return Math.max(
			...labels.map((label) => label.length * FALLBACK_CHAR_WIDTH),
		);
	}
	context.font = `${AXIS_FONT_SIZE}px ${getComputedStyle(document.body).fontFamily}`;
	return Math.max(...labels.map((label) => context.measureText(label).width));
}

// A speed label drawn as one line of text. Recharts wraps tick labels it judges too wide
// for the axis, which split a label such as 1000 KB/s across two lines.
function SpeedTick({
	x,
	y,
	payload,
	label,
}: {
	x?: number;
	y?: number;
	payload?: { value: number };
	label: (bytesPerSecond: number) => string;
}) {
	return (
		<text
			x={x}
			y={y}
			dy="0.32em"
			textAnchor="end"
			fontSize={AXIS_FONT_SIZE}
			fill="currentColor"
		>
			{label(payload?.value ?? 0)}
		</text>
	);
}

interface TransferChartProps {
	data: TransferHistoryPoint[];
	height?: number;
	rangeHours: number;
}

function formatTick(ts: string, rangeHours: number): string {
	const d = new Date(ts);
	if (rangeHours > 48) {
		return d.toLocaleDateString([], { month: "short", day: "numeric" });
	}
	return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

interface TooltipEntry {
	name?: string;
	value?: number;
	color?: string;
}

function ChartTooltip({
	active,
	payload,
	label,
}: {
	active?: boolean;
	payload?: TooltipEntry[];
	label?: string;
}) {
	if (!active || !payload || payload.length === 0) return null;
	return (
		<div className="rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-lg">
			<p className="text-muted-foreground mb-1">
				{label ? new Date(label).toLocaleString() : ""}
			</p>
			{payload.map((entry, i) => (
				<p key={i} style={{ color: entry.color }}>
					{entry.name}: {formatSpeed(entry.value ?? 0)}
				</p>
			))}
		</div>
	);
}

export default function TransferChart({
	data,
	height = TRANSFER_CHART_HEIGHT,
	rangeHours,
}: TransferChartProps) {
	if (!data || data.length === 0) {
		return (
			<div
				className="flex items-center justify-center text-sm text-muted-foreground"
				style={{ height }}
			>
				No history yet. Data is collected every minute.
			</div>
		);
	}

	const axis = speedAxis(
		Math.max(
			...data.map((point) =>
				Math.max(point.download_speed ?? 0, point.upload_speed ?? 0),
			),
		),
	);
	const axisWidth =
		Math.ceil(widestLabel(axis.ticks.map(axis.label))) + AXIS_LABEL_GAP;

	return (
		<ResponsiveContainer width="100%" height={height}>
			<AreaChart
				data={data}
				// Room above the plot for the top tick label, which is centered on the top grid line.
				margin={{ top: AXIS_FONT_SIZE, right: 8, left: 0, bottom: 0 }}
			>
				<defs>
					<linearGradient id="dlFill" x1="0" y1="0" x2="0" y2="1">
						<stop
							offset="0%"
							stopColor={DL_COLOR}
							stopOpacity={0.35}
						/>
						<stop
							offset="100%"
							stopColor={DL_COLOR}
							stopOpacity={0}
						/>
					</linearGradient>
					<linearGradient id="ulFill" x1="0" y1="0" x2="0" y2="1">
						<stop
							offset="0%"
							stopColor={UL_COLOR}
							stopOpacity={0.35}
						/>
						<stop
							offset="100%"
							stopColor={UL_COLOR}
							stopOpacity={0}
						/>
					</linearGradient>
				</defs>
				<CartesianGrid
					strokeDasharray="3 3"
					stroke="currentColor"
					className="text-border"
					opacity={0.4}
				/>
				<XAxis
					dataKey="timestamp"
					tickFormatter={(v) => formatTick(v, rangeHours)}
					tick={{ fontSize: AXIS_FONT_SIZE }}
					stroke="currentColor"
					className="text-muted-foreground"
					minTickGap={40}
				/>
				<YAxis
					ticks={axis.ticks}
					domain={[0, axis.ticks[axis.ticks.length - 1]]}
					interval={0}
					tick={<SpeedTick label={axis.label} />}
					stroke="currentColor"
					className="text-muted-foreground"
					width={axisWidth}
				/>
				<Tooltip content={<ChartTooltip />} />
				<Area
					type="monotone"
					dataKey="download_speed"
					name="Download"
					stroke={DL_COLOR}
					fill="url(#dlFill)"
					strokeWidth={2}
					isAnimationActive={false}
				/>
				<Area
					type="monotone"
					dataKey="upload_speed"
					name="Upload"
					stroke={UL_COLOR}
					fill="url(#ulFill)"
					strokeWidth={2}
					isAnimationActive={false}
				/>
			</AreaChart>
		</ResponsiveContainer>
	);
}
