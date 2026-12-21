import { useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export const TRANSCODING_JOBS_KEY = ["transcoding-jobs"];

// Jobs shown at once. The pager reaches the rest.
export const JOBS_PER_PAGE = 50;
// How often the shown page is read while a job on it is queued or running, and otherwise.
export const ACTIVE_JOBS_POLL_MS = 2_000;
export const IDLE_JOBS_POLL_MS = 30_000;

export interface TranscodingJob {
	id: number;
	// Null for a job a rule created.
	userId: number | null;
	mediaTitle?: string;
	inputPath: string;
	outputPath?: string;
	outputAction: string;
	status: string;
	progress: number;
	currentFrame?: number;
	totalFrames?: number;
	fps?: number;
	speed?: string;
	bitrate?: string;
	fileSizeInput?: number;
	fileSizeOutput?: number;
	errorMessage?: string;
	createdAt: string;
	startedAt?: string;
	completedAt?: string;
	profileId?: number;
	hardwareAccelType?: string;
	hardwareAccelDevice?: number;
}

function isActive(job: TranscodingJob): boolean {
	return job.status === "queued" || job.status === "processing";
}

interface TranscodingJobPage {
	items: TranscodingJob[];
	total: number;
}

// One page of the transcoding jobs, newest first, with the total for the pager. Only the page
// on screen is ever read, so the size of the finished history does not matter.
export function useTranscodingJobs(): {
	jobs: TranscodingJob[] | undefined;
	total: number;
	page: number;
	pageCount: number;
	setPage: (page: number) => void;
	isLoading: boolean;
} {
	const [page, setPage] = useState(1);
	const { data, isLoading, isPlaceholderData } = useQuery({
		queryKey: [...TRANSCODING_JOBS_KEY, page],
		queryFn: async ({ signal }): Promise<TranscodingJobPage> => {
			const response = await api.get("/transcoding/jobs/page", {
				params: {
					limit: JOBS_PER_PAGE,
					offset: (page - 1) * JOBS_PER_PAGE,
				},
				signal,
			});
			return response.data;
		},
		placeholderData: keepPreviousData,
		refetchInterval: (query) =>
			query.state.data?.items.some(isActive)
				? ACTIVE_JOBS_POLL_MS
				: IDLE_JOBS_POLL_MS,
	});

	const total = data?.total ?? 0;
	const pageCount = Math.max(1, Math.ceil(total / JOBS_PER_PAGE));
	// The page shown no longer exists once enough jobs are gone, so the last one takes its place.
	if (data && !isPlaceholderData && page > pageCount) setPage(pageCount);

	return { jobs: data?.items, total, page, pageCount, setPage, isLoading };
}
