"use client";

import {
	Area,
	AreaChart,
	CartesianGrid,
	ResponsiveContainer,
	Tooltip,
	XAxis,
	YAxis,
} from "recharts";
import { LOAD_WINDOW_SECONDS, type LoadPoint } from "@/lib/playbackActivity";
import {
	LOAD_CHART_HEIGHT,
	SERIES_COLORS,
	type LoadSeries,
} from "./loadSeries";

const AXIS_FONT_SIZE = 11;
// A pause between samples longer than this breaks the line instead of bridging it.
const GAP_SECONDS = 12;
// Time ticks every two minutes across the window.
const TICK_SECONDS = 120;

type ChartRow = { at: number } & Partial<
	Record<keyof LoadPoint, number | null>
>;

// The points with an empty row inside every long pause, so the area stops there.
export function chartRows(points: LoadPoint[]): ChartRow[] {
	const rows: ChartRow[] = [];
	points.forEach((point, index) => {
		const previous = points[index - 1];
		if (previous && point.at - previous.at > GAP_SECONDS) {
			rows.push({ at: (previous.at + point.at) / 2 });
		}
		rows.push(point);
	});
	return rows;
}

// Steps tried for an axis without a fixed top, scaled by powers of ten.
const AXIS_STEPS = [1, 2, 2.5, 5, 10];

// Round ticks from zero to just above highest, two steps tall at the least. scale converts
// the values into the unit the labels show, such as bits from bytes, so ticks are round there.
export function niceTicks(highest: number, scale = 1): number[] {
	const shown = highest * scale;
	if (!(shown > 0)) return [0, 1 / scale];
	const rough = shown / 2;
	const power = Math.pow(10, Math.floor(Math.log10(rough)));
	const step =
		(AXIS_STEPS.find((item) => item * power >= rough) ?? 10) * power;
	const count = Math.max(2, Math.ceil(shown / step - 1e-9));
	return Array.from(
		{ length: count + 1 },
		(_, index) => (index * step) / scale,
	);
}

// A value label kept on one line. Recharts wraps tick labels it judges too wide.
function ValueTick({
	x,
	y,
	payload,
	format,
}: {
	x?: number;
	y?: number;
	payload?: { value: number };
	format: (value: number | null | undefined) => string;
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
			{format(payload?.value ?? 0)}
		</text>
	);
}

function clock(seconds: number): string {
	return new Date(seconds * 1000).toLocaleTimeString([], {
		hour: "2-digit",
		minute: "2-digit",
	});
}

interface TooltipEntry {
	name?: string;
	value?: number | null;
	color?: string;
}

function LoadTooltip({
	active,
	payload,
	label,
	format,
}: {
	active?: boolean;
	payload?: TooltipEntry[];
	label?: number;
	format: (value: number | null | undefined) => string;
}) {
	if (!active || !payload || payload.length === 0) return null;
	return (
		<div className="rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-lg">
			<p className="text-muted-foreground mb-1">
				{label
					? new Date(label * 1000).toLocaleTimeString([], {
							hour: "2-digit",
							minute: "2-digit",
							second: "2-digit",
						})
					: ""}
			</p>
			{payload.map((entry) => (
				<p key={entry.name} className="flex items-center gap-2">
					<span
						className="w-2 h-2 rounded-full"
						style={{ backgroundColor: entry.color }}
					/>
					{entry.name} {format(entry.value)}
				</p>
			))}
		</div>
	);
}

// An area chart of load points over the last LOAD_WINDOW_SECONDS, ending at the newest point.
export default function LoadChart({
	points,
	series,
	format,
	maxValue,
	axisWidth = 40,
	unitScale = 1,
}: {
	points: LoadPoint[];
	series: LoadSeries[];
	format: (value: number | null | undefined) => string;
	// The top of the value axis. Without it the axis fits the highest value.
	maxValue?: number;
	// Converts values into the unit the labels show, for round ticks in that unit.
	unitScale?: number;
	axisWidth?: number;
}) {
	if (points.length === 0) {
		return (
			<div
				className="flex items-center justify-center text-sm text-muted-foreground rounded-lg bg-muted"
				style={{ height: LOAD_CHART_HEIGHT }}
			>
				Collecting samples
			</div>
		);
	}
	const end = points[points.length - 1].at;
	const start = end - LOAD_WINDOW_SECONDS;
	const ticks: number[] = [];
	for (
		let tick = Math.ceil(start / TICK_SECONDS) * TICK_SECONDS;
		tick <= end;
		tick += TICK_SECONDS
	) {
		ticks.push(tick);
	}
	const highest = Math.max(
		0,
		...points.flatMap((point) =>
			series.map((item) => Number(point[item.key] ?? 0)),
		),
	);
	const valueTicks =
		maxValue !== undefined
			? [0, maxValue / 2, maxValue]
			: niceTicks(highest, unitScale);
	const top = valueTicks[valueTicks.length - 1];
	return (
		<ResponsiveContainer width="100%" height={LOAD_CHART_HEIGHT}>
			<AreaChart
				data={chartRows(points)}
				margin={{ top: AXIS_FONT_SIZE, right: 8, left: 0, bottom: 0 }}
			>
				<defs>
					{series.map((item, index) => (
						<linearGradient
							key={item.key}
							id={`load-${item.key}`}
							x1="0"
							y1="0"
							x2="0"
							y2="1"
						>
							<stop
								offset="0%"
								stopColor={SERIES_COLORS[index]}
								stopOpacity={0.3}
							/>
							<stop
								offset="100%"
								stopColor={SERIES_COLORS[index]}
								stopOpacity={0}
							/>
						</linearGradient>
					))}
				</defs>
				<CartesianGrid
					strokeDasharray="3 3"
					stroke="currentColor"
					className="text-border"
					opacity={0.4}
					vertical={false}
				/>
				<XAxis
					dataKey="at"
					type="number"
					domain={[start, end]}
					ticks={ticks}
					tickFormatter={clock}
					tick={{ fontSize: AXIS_FONT_SIZE }}
					stroke="currentColor"
					className="text-muted-foreground"
					allowDataOverflow
				/>
				<YAxis
					domain={[0, top]}
					ticks={valueTicks}
					interval={0}
					tick={<ValueTick format={format} />}
					stroke="currentColor"
					className="text-muted-foreground"
					width={axisWidth}
				/>
				<Tooltip
					content={<LoadTooltip format={format} />}
					cursor={{ stroke: "currentColor", strokeOpacity: 0.3 }}
				/>
				{series.map((item, index) => (
					<Area
						key={item.key}
						type="monotone"
						dataKey={item.key}
						name={item.label}
						stroke={SERIES_COLORS[index]}
						fill={`url(#load-${item.key})`}
						strokeWidth={2}
						isAnimationActive={false}
						connectNulls={false}
					/>
				))}
			</AreaChart>
		</ResponsiveContainer>
	);
}
