"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export type ImportJobStatus =
	| "queued"
	| "running"
	| "completed"
	| "failed"
	| "cancelled";

// A library import scan or import running in the background, as GET /library-import/jobs/{id} serves it.
export interface ImportJob {
	id: number;
	kind: "music_scan" | "music_import";
	status: ImportJobStatus;
	cancel_requested: boolean;
	progress: {
		files_total: number;
		files_scanned: number;
		albums_total: number;
		albums_matched: number;
		files_imported: number;
		files_processed: number;
	};
	result: unknown;
	error: string | null;
}

const FINISHED_STATUSES: ImportJobStatus[] = [
	"completed",
	"failed",
	"cancelled",
];
// Milliseconds between two reads of a running job.
export const IMPORT_JOB_POLL_MS = 1000;

export const isFinishedJob = (job: ImportJob | undefined) =>
	!!job && FINISHED_STATUSES.includes(job.status);

// Polls one library import job until it ends, then hands the finished job to onFinished
// once. start begins following a job by its id, and cancel asks the running job to stop.
export function useLibraryImportJob(onFinished: (job: ImportJob) => void) {
	const [jobId, setJobId] = useState<number | null>(null);
	const finishedRef = useRef(onFinished);
	useEffect(() => {
		finishedRef.current = onFinished;
	});

	const jobQuery = useQuery({
		queryKey: ["library-import-job", jobId],
		queryFn: async () => {
			const response = await api.get(`/library-import/jobs/${jobId}`);
			const job = response.data as ImportJob;
			if (isFinishedJob(job)) {
				setJobId(null);
				finishedRef.current(job);
			}
			return job;
		},
		enabled: jobId !== null,
		refetchInterval: (query) =>
			isFinishedJob(query.state.data) ? false : IMPORT_JOB_POLL_MS,
		gcTime: 0,
	});

	const cancelMutation = useMutation({
		meta: { inlineError: true },
		mutationFn: async (id: number) => {
			const response = await api.post(
				`/library-import/jobs/${id}/cancel`,
			);
			return response.data as ImportJob;
		},
	});

	const job = jobId !== null ? jobQuery.data : undefined;
	return {
		start: (id: number) => setJobId(id),
		job: job?.id === jobId ? job : undefined,
		isActive: jobId !== null,
		cancel: () => {
			if (jobId !== null) cancelMutation.mutate(jobId);
		},
		isCancelling:
			cancelMutation.isPending || !!(job && job.cancel_requested),
		pollError: jobQuery.error,
		cancelError: cancelMutation.error,
	};
}
