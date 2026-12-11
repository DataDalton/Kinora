"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Cpu, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import {
	codecLabels,
	type PipelineHardware,
	type PipelineHardwareResponse,
} from "@/lib/conversionBenchmarks";

export const pipelineHardwareQueryKey = ["pipeline-hardware"];

const kindLabels: Record<string, string> = {
	nvidia: "NVIDIA GPU",
	intel: "Intel GPU",
	amd: "AMD GPU",
	cpu: "CPU only",
};

// GPU encoder names per kind and codec, in the order the backend prefers them.
const gpuEncoders: Record<string, Record<string, string[]>> = {
	nvidia: { h264: ["h264_nvenc"], hevc: ["hevc_nvenc"], av1: ["av1_nvenc"] },
	intel: {
		h264: ["h264_qsv", "h264_vaapi"],
		hevc: ["hevc_qsv", "hevc_vaapi"],
		av1: ["av1_qsv", "av1_vaapi"],
	},
	amd: { h264: ["h264_vaapi"], hevc: ["hevc_vaapi"], av1: ["av1_vaapi"] },
};
const softwareEncoders: Record<string, string[]> = {
	h264: ["libx264"],
	hevc: ["libx265"],
	av1: ["libsvtav1", "libaom-av1"],
};
const toneMapLabels: Record<string, string> = {
	libplacebo: "libplacebo on the GPU",
	tonemap_opencl: "OpenCL on the GPU",
	tonemap_vaapi: "VAAPI on the GPU",
	lut3d: "Lookup table on the CPU",
	"zscale+tonemap": "zscale and tonemap on the CPU",
};

function EncoderList({ hardware }: { hardware: PipelineHardware }) {
	const working = new Set(hardware.encoders);
	return (
		<ul className="space-y-1">
			{["h264", "hevc", "av1"].map((codec) => {
				const gpu = (gpuEncoders[hardware.kind]?.[codec] ?? []).find(
					(name) => working.has(name),
				);
				const cpu = softwareEncoders[codec].find((name) =>
					working.has(name),
				);
				return (
					<li
						key={codec}
						className="text-sm flex items-center gap-2 pl-2"
					>
						<span
							className={
								gpu || cpu ? "text-green-500" : "text-red-500"
							}
						>
							●
						</span>
						<span className="font-medium">
							{codecLabels[codec]}:
						</span>
						<span>
							{[gpu && `${gpu} (GPU)`, cpu && `${cpu} (CPU)`]
								.filter(Boolean)
								.join(", ") || "No working encoder"}
						</span>
					</li>
				);
			})}
		</ul>
	);
}

function HardwareCard({
	title,
	hardware,
}: {
	title: string;
	hardware: PipelineHardware | null;
}) {
	if (!hardware) {
		return (
			<div className="p-4 rounded-lg border border-border bg-background">
				<h4 className="font-medium mb-1">{title}</h4>
				<p className="text-sm text-muted-foreground">
					Not reported yet. Press Detect Hardware to test it.
				</p>
			</div>
		);
	}
	const gpuDecoded = hardware.kind === "cpu" ? [] : hardware.decoders;
	const gpuScaler = hardware.filters.find((name) =>
		["scale_cuda", "scale_vaapi"].includes(name),
	);
	return (
		<div className="p-4 rounded-lg border border-border bg-background">
			<h4 className="font-medium mb-2">{title}</h4>
			<dl className="grid grid-cols-1 md:grid-cols-2 gap-1 text-sm mb-3">
				<dt className="text-muted-foreground">Converts on</dt>
				<dd>
					{kindLabels[hardware.kind] ?? hardware.kind}
					{hardware.device && hardware.kind !== "cpu"
						? `, device ${hardware.device}`
						: ""}
				</dd>
				<dt className="text-muted-foreground">GPU decoding</dt>
				<dd>
					{gpuDecoded.length
						? gpuDecoded
								.map((codec) => codecLabels[codec] ?? codec)
								.join(", ")
						: "None, the CPU decodes"}
				</dd>
				<dt className="text-muted-foreground">Resizing</dt>
				<dd>{gpuScaler ? `${gpuScaler} on the GPU` : "On the CPU"}</dd>
				<dt className="text-muted-foreground">HDR tone mapping</dt>
				<dd>
					{hardware.toneMapFilter
						? (toneMapLabels[hardware.toneMapFilter] ??
							hardware.toneMapFilter)
						: "Not available"}
				</dd>
				{hardware.encoderSessionLimit ? (
					<>
						<dt className="text-muted-foreground">
							GPU encodes at once
						</dt>
						<dd>{hardware.encoderSessionLimit}</dd>
					</>
				) : null}
			</dl>
			<h5 className="text-sm font-medium text-muted-foreground mb-2">
				Encoders
			</h5>
			<EncoderList hardware={hardware} />
			{hardware.notes.length > 0 && (
				<ul className="mt-3 space-y-1">
					{hardware.notes.map((note) => (
						<li
							key={note}
							className="text-sm text-muted-foreground flex items-start gap-2"
						>
							<AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
							<span>{note}</span>
						</li>
					))}
				</ul>
			)}
		</div>
	);
}

// What the stream service and the transcode worker each found when they tested their
// hardware, which is what playback and batch conversion actually use.
export default function ConversionHardwarePanel() {
	const { data, isPending } = useQuery<PipelineHardwareResponse>({
		queryKey: pipelineHardwareQueryKey,
		queryFn: async () =>
			(await api.get("/transcoding/hardware/pipeline")).data,
	});
	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-3 flex items-center gap-2">
				<Cpu className="w-4 h-4" />
				Conversion pipeline
			</h3>
			{isPending ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
					<HardwareCard
						title="Playback (stream service)"
						hardware={data?.stream ?? null}
					/>
					<HardwareCard
						title="Batch jobs (transcode worker)"
						hardware={data?.transcode ?? null}
					/>
				</div>
			)}
		</div>
	);
}
