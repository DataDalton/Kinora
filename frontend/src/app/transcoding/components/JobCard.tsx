import { memo } from "react";
import {
	AlertCircle,
	CheckCircle,
	ChevronDown,
	ChevronUp,
	Clock,
	Loader2,
	Trash2,
	XCircle,
} from "lucide-react";
import { formatBytes, formatDuration } from "@/lib/format";
import type { TranscodingJob } from "../useTranscodingJobs";

// Time a job ran, up to its end or up to now while it still runs.
function elapsedText(start?: string, end?: string): string {
	if (!start) return "N/A";
	const endTime = end ? new Date(end) : new Date();
	return formatDuration(
		(endTime.getTime() - new Date(start).getTime()) / 1000,
	);
}

function getStatusIcon(status: string) {
	switch (status) {
		case "completed":
			return <CheckCircle className="w-5 h-5 text-green-500" />;
		case "failed":
			return <XCircle className="w-5 h-5 text-red-500" />;
		case "processing":
			return <Loader2 className="w-5 h-5 text-blue-500 animate-spin" />;
		case "queued":
			return <Clock className="w-5 h-5 text-yellow-500" />;
		case "cancelled":
			return <XCircle className="w-5 h-5 text-gray-500" />;
		default:
			return <AlertCircle className="w-5 h-5 text-gray-500" />;
	}
}

function getStatusColor(status: string): string {
	switch (status) {
		case "completed":
			return "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200";
		case "failed":
			return "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200";
		case "processing":
			return "bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200";
		case "queued":
			return "bg-yellow-100 text-yellow-800 dark:bg-yellow-900 dark:text-yellow-200";
		case "cancelled":
			return "bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-200";
		default:
			return "bg-gray-100 text-gray-800 dark:bg-gray-800 dark:text-gray-200";
	}
}

// One transcoding job. It renders again only when its own job changes, so the progress of a
// running job leaves the finished ones alone.
const JobCard = memo(function JobCard({
	job,
	isExpanded,
	cancelPending,
	onToggle,
	onCancel,
}: {
	job: TranscodingJob;
	isExpanded: boolean;
	cancelPending: boolean;
	onToggle: (jobId: number) => void;
	onCancel: (jobId: number) => void;
}) {
	return (
		<div className="border border-border rounded-lg bg-card overflow-hidden">
			<div className="p-4">
				<div className="flex items-start justify-between mb-2">
					<div className="flex-1">
						<div className="flex items-center gap-2 mb-1">
							{getStatusIcon(job.status)}
							<h3 className="font-semibold">
								{job.mediaTitle || "Untitled"}
							</h3>
							<span
								className={`px-2 py-1 rounded text-xs font-medium ${getStatusColor(
									job.status,
								)}`}
							>
								{job.status}
							</span>
						</div>
						<p className="text-sm text-muted-foreground truncate">
							{job.inputPath}
						</p>
					</div>
					<div className="flex items-center gap-2">
						<button
							onClick={() => onToggle(job.id)}
							className="p-2 hover:bg-accent rounded transition cursor-pointer"
							title="Show details"
						>
							{isExpanded ? (
								<ChevronUp className="w-4 h-4" />
							) : (
								<ChevronDown className="w-4 h-4" />
							)}
						</button>
						{["pending", "queued", "processing"].includes(
							job.status,
						) && (
							<button
								onClick={() => onCancel(job.id)}
								disabled={cancelPending}
								className="p-2 hover:bg-destructive/10 text-destructive rounded transition cursor-pointer"
								title="Cancel job"
							>
								<Trash2 className="w-4 h-4" />
							</button>
						)}
					</div>
				</div>

				{/* Progress Bar */}
				{job.status === "processing" && (
					<div className="mt-3">
						<div className="flex justify-between text-xs mb-1">
							<span className="text-muted-foreground">
								{job.progress?.toFixed(1)}%
							</span>
							<span className="text-muted-foreground">
								{job.fps?.toFixed(1)} fps | {job.speed || "N/A"}
							</span>
						</div>
						<div className="w-full bg-secondary rounded-full h-2 overflow-hidden">
							<div
								className="bg-primary h-2 rounded-full transition-all duration-300"
								style={{
									width: `${job.progress || 0}%`,
								}}
							/>
						</div>
						{job.currentFrame && job.totalFrames && (
							<div className="text-xs text-muted-foreground mt-1">
								Frame {job.currentFrame.toLocaleString()} /{" "}
								{job.totalFrames.toLocaleString()}
							</div>
						)}
					</div>
				)}

				{/* Expanded Details */}
				{isExpanded && (
					<div className="mt-4 pt-4 border-t border-border space-y-2 text-sm">
						<div className="grid grid-cols-2 gap-4">
							<div>
								<span className="text-muted-foreground">
									Output Action:
								</span>
								<span className="ml-2 font-medium">
									{job.outputAction}
								</span>
							</div>
							<div>
								<span className="text-muted-foreground">
									File Size:
								</span>
								<span className="ml-2 font-medium">
									{formatBytes(job.fileSizeInput, "N/A")}
									{job.fileSizeOutput && (
										<>
											{" "}
											→{" "}
											{formatBytes(
												job.fileSizeOutput,
												"N/A",
											)}
										</>
									)}
								</span>
							</div>
							{job.hardwareAccelType && (
								<div>
									<span className="text-muted-foreground">
										Hardware:
									</span>
									<span className="ml-2 font-medium">
										{job.hardwareAccelType?.toUpperCase() ||
											"UNKNOWN"}
										{job.hardwareAccelDevice !== null &&
											` [${job.hardwareAccelDevice}]`}
									</span>
								</div>
							)}
							<div>
								<span className="text-muted-foreground">
									Duration:
								</span>
								<span className="ml-2 font-medium">
									{elapsedText(
										job.startedAt,
										job.completedAt,
									)}
								</span>
							</div>
						</div>
						{job.outputPath && (
							<div>
								<span className="text-muted-foreground">
									Output Path:
								</span>
								<p className="text-xs mt-1 break-all">
									{job.outputPath}
								</p>
							</div>
						)}
						{job.errorMessage && (
							<div className="p-2 bg-destructive/10 text-destructive rounded text-xs">
								<strong>Error:</strong> {job.errorMessage}
							</div>
						)}
					</div>
				)}
			</div>
		</div>
	);
});

export default JobCard;
