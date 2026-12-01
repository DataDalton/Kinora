"use client";

import type { ImportJob } from "@/hooks/useLibraryImportJob";

interface ProgressLineProps {
	label: string;
	done: number;
	total: number;
}

function ProgressLine({ label, done, total }: ProgressLineProps) {
	const percent = total > 0 ? Math.min(100, (done / total) * 100) : 0;
	return (
		<div>
			<div className="flex justify-between text-sm text-zinc-400">
				<span>{label}</span>
				<span>
					{done} of {total}
				</span>
			</div>
			<div
				className="w-full h-2 bg-zinc-800 rounded-full overflow-hidden mt-1"
				role="progressbar"
				aria-label={label}
				aria-valuenow={done}
				aria-valuemin={0}
				aria-valuemax={total}
			>
				<div
					className="h-full bg-blue-500"
					style={{ width: `${percent}%` }}
				/>
			</div>
		</div>
	);
}

// Progress of a running music scan or import. A scan counts the files it has read and the
// albums it has matched, and an import counts the files it has handled and imported.
export default function ImportJobProgress({ job }: { job?: ImportJob }) {
	if (!job) return null;
	const progress = job.progress;
	return (
		<div className="w-full max-w-md space-y-3 mt-6">
			{job.kind === "music_scan" ? (
				<>
					<ProgressLine
						label="Files scanned"
						done={progress.files_scanned}
						total={progress.files_total}
					/>
					{progress.albums_total > 0 && (
						<ProgressLine
							label="Albums matched"
							done={progress.albums_matched}
							total={progress.albums_total}
						/>
					)}
				</>
			) : (
				<>
					<ProgressLine
						label="Files processed"
						done={progress.files_processed}
						total={progress.files_total}
					/>
					<p className="text-sm text-zinc-400">
						{progress.files_imported} files imported so far
					</p>
				</>
			)}
		</div>
	);
}
