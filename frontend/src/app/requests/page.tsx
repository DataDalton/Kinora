"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
	Clock,
	Check,
	X,
	MessageSquare,
	User,
	Calendar,
	XCircle,
	ExternalLink,
} from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import { api } from "@/lib/api";
import {
	getRequests,
	approveRequest,
	denyRequest,
	cancelRequest,
	getRequestCounts,
} from "@/lib/api/requests";
import { MediaRequest, MediaRequestCount } from "@/types/request";
import PageHeader from "@/components/PageHeader";
import { useToast } from "@/components/toast/ToastProvider";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { relativeTime } from "@/lib/format";
import {
	mediaItemPath,
	mediaTypeIcon,
	mediaTypeOf,
	useMediaTypes,
} from "@/lib/mediaTypes";
import { PLACEHOLDER_POSTER, posterUrl } from "@/lib/posterUrl";
import ConfirmModal from "@/components/ConfirmModal";
import { LoadError } from "@/components/ListState";
import { cardGridStyle, pageWidthClass } from "@/lib/pageLayout";
import { apiErrorMessage } from "@/lib/apiError";

type StatusFilter = "all" | "pending" | "approved" | "denied" | "cancelled";

interface CurrentUser {
	id: number;
	username: string;
}

export default function RequestsPage() {
	const queryClient = useQueryClient();
	const { canApprove } = usePermissions();
	const { data: mediaCatalog } = useMediaTypes();
	const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
	const [selectedRequest, setSelectedRequest] = useState<MediaRequest | null>(
		null,
	);
	const [showDetailModal, setShowDetailModal] = useState(false);
	const [reviewNotes, setReviewNotes] = useState("");
	// The request a deny was asked for, until it is confirmed.
	const [denyTarget, setDenyTarget] = useState<MediaRequest | null>(null);
	const toast = useToast();

	// Fetch current user for ownership checks
	const { data: currentUser } = useQuery<CurrentUser>({
		queryKey: ["current-user"],
		queryFn: async () => {
			const response = await api.get("/auth/me");
			return response.data;
		},
	});

	// Fetch request counts with polling
	const { data: counts } = useQuery<MediaRequestCount>({
		queryKey: ["request-counts"],
		queryFn: getRequestCounts,
		refetchInterval: 30000,
	});

	// Fetch requests based on filter
	const {
		data: requests,
		isLoading,
		error: requestsError,
		refetch,
		isFetching,
	} = useQuery<MediaRequest[]>({
		queryKey: ["requests", statusFilter],
		queryFn: () =>
			getRequests(statusFilter === "all" ? undefined : statusFilter),
		refetchInterval: 30000,
	});

	const requestMedia = (request: MediaRequest) => ({
		poster: request.posterPath,
		name: request.title,
	});

	// Approve mutation
	const approveMutation = useMutation({
		mutationFn: ({
			request,
			notes,
		}: {
			request: MediaRequest;
			notes?: string;
		}) => approveRequest(request.id, notes),
		onSuccess: (_data, { request }) => {
			queryClient.invalidateQueries({ queryKey: ["requests"] });
			queryClient.invalidateQueries({ queryKey: ["request-counts"] });
			setShowDetailModal(false);
			setSelectedRequest(null);
			setReviewNotes("");
			toast.success("Request approved", { media: requestMedia(request) });
		},
		onError: (error: any, variables) => {
			toast.error("Couldn't approve request", {
				media: requestMedia(variables.request),
				description: apiErrorMessage(error, ""),
				actions: [
					{
						label: "Retry",
						onClick: () => {
							approveMutation.mutate(variables);
						},
					},
				],
			});
		},
	});

	// Deny mutation
	const denyMutation = useMutation({
		mutationFn: ({
			request,
			notes,
		}: {
			request: MediaRequest;
			notes?: string;
		}) => denyRequest(request.id, notes),
		onSuccess: (_data, { request }) => {
			queryClient.invalidateQueries({ queryKey: ["requests"] });
			queryClient.invalidateQueries({ queryKey: ["request-counts"] });
			setShowDetailModal(false);
			setSelectedRequest(null);
			setReviewNotes("");
			toast.info("Request denied", { media: requestMedia(request) });
		},
		onError: (error: any, variables) => {
			toast.error("Couldn't deny request", {
				media: requestMedia(variables.request),
				description: apiErrorMessage(error, ""),
				actions: [
					{
						label: "Retry",
						onClick: () => {
							denyMutation.mutate(variables);
						},
					},
				],
			});
		},
	});

	// Cancel mutation
	const cancelMutation = useMutation({
		mutationFn: (request: MediaRequest) => cancelRequest(request.id),
		onSuccess: (_data, request) => {
			queryClient.invalidateQueries({ queryKey: ["requests"] });
			queryClient.invalidateQueries({ queryKey: ["request-counts"] });
			setShowDetailModal(false);
			setSelectedRequest(null);
			toast.info("Request cancelled", { media: requestMedia(request) });
		},
		onError: (error: any, request) => {
			toast.error("Couldn't cancel request", {
				media: requestMedia(request),
				description: apiErrorMessage(error, ""),
				actions: [
					{
						label: "Retry",
						onClick: () => {
							cancelMutation.mutate(request);
						},
					},
				],
			});
		},
	});

	const detailBackdropProps = useModalDismiss({
		onClose: () => setShowDetailModal(false),
		isOpen: showDetailModal && selectedRequest !== null,
		closeOnOutsideClick: false,
		disabled:
			approveMutation.isPending ||
			denyMutation.isPending ||
			cancelMutation.isPending,
	});

	// The page of the title an approved request added to the library.
	const createdPath = (request: MediaRequest) =>
		request.status === "approved"
			? mediaItemPath(
					mediaCatalog,
					request.mediaType,
					request.createdMediaId,
				)
			: null;

	const getMediaTypeIcon = (mediaType: string) => {
		const Icon = mediaTypeIcon(mediaType);
		return <Icon className="w-4 h-4" />;
	};

	const getMediaTypeBadge = (mediaType: string) => {
		const colors: Record<string, string> = {
			movie: "bg-blue-500/20 text-blue-400 border-blue-500/50",
			show: "bg-purple-500/20 text-purple-400 border-purple-500/50",
			anime: "bg-pink-500/20 text-pink-400 border-pink-500/50",
			album: "bg-green-500/20 text-green-400 border-green-500/50",
		};

		return (
			<span
				className={`flex items-center gap-1 px-2 py-1 text-xs rounded border font-medium ${colors[mediaType] || colors.movie}`}
			>
				{getMediaTypeIcon(mediaType)}
				{mediaTypeOf(mediaCatalog, mediaType)?.label ?? "Media"}
			</span>
		);
	};

	const getStatusBadge = (status: string) => {
		const config: Record<
			string,
			{ color: string; icon: React.ReactNode; label: string }
		> = {
			pending: {
				color: "bg-yellow-500/20 text-yellow-400 border-yellow-500/50",
				icon: <Clock className="w-3 h-3" />,
				label: "Pending",
			},
			approved: {
				color: "bg-green-500/20 text-green-400 border-green-500/50",
				icon: <Check className="w-3 h-3" />,
				label: "Approved",
			},
			denied: {
				color: "bg-red-500/20 text-red-400 border-red-500/50",
				icon: <X className="w-3 h-3" />,
				label: "Denied",
			},
			cancelled: {
				color: "bg-gray-500/20 text-gray-400 border-gray-500/50",
				icon: <XCircle className="w-3 h-3" />,
				label: "Cancelled",
			},
		};

		const { color, icon, label } = config[status] || config.pending;

		return (
			<span
				className={`flex items-center gap-1 px-2 py-1 text-xs rounded border font-medium ${color}`}
			>
				{icon}
				{label}
			</span>
		);
	};

	// canApprove resolves the singular request media type through the backend media type map.
	const canApproveRequest = (request: MediaRequest) =>
		canApprove(request.mediaType);

	const isOwnRequest = (request: MediaRequest) => {
		return currentUser && request.userId === currentUser.id;
	};

	const handleOpenDetail = (request: MediaRequest) => {
		setSelectedRequest(request);
		setShowDetailModal(true);
		setReviewNotes("");
	};

	const handleApprove = (request: MediaRequest) => {
		approveMutation.mutate({
			request,
			notes: reviewNotes || undefined,
		});
	};

	const confirmDeny = () => {
		if (denyTarget)
			denyMutation.mutate({
				request: denyTarget,
				notes: reviewNotes || undefined,
			});
		setDenyTarget(null);
	};

	const handleCancel = (request: MediaRequest) => {
		cancelMutation.mutate(request);
	};

	const filterTabs = [
		{ id: "all" as StatusFilter, label: "All", count: counts?.total || 0 },
		{
			id: "pending" as StatusFilter,
			label: "Pending",
			count: counts?.pending || 0,
		},
		{
			id: "approved" as StatusFilter,
			label: "Approved",
			count: counts?.approved || 0,
		},
		{
			id: "denied" as StatusFilter,
			label: "Denied",
			count: counts?.denied || 0,
		},
		{
			id: "cancelled" as StatusFilter,
			label: "Cancelled",
			count: counts?.cancelled || 0,
		},
	];

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Requests"
				description="View and manage media requests"
				gradientFrom="orange-600/10"
				gradientVia="amber-600/10"
				gradientTo="yellow-600/10"
			/>

			<div className={`${pageWidthClass("wide")} py-8`}>
				{/* Filter Tabs */}
				<div className="flex gap-2 flex-wrap mb-6">
					{filterTabs.map((tab) => (
						<button
							key={tab.id}
							onClick={() => setStatusFilter(tab.id)}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								statusFilter === tab.id
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							{tab.label}
							<span
								className={`text-xs px-2 py-0.5 rounded-full ${
									statusFilter === tab.id
										? "bg-primary-foreground/20"
										: "bg-muted"
								}`}
							>
								{tab.count}
							</span>
						</button>
					))}
				</div>

				{/* Loading State */}
				{isLoading ? (
					<div className="text-center py-12">
						<div className="animate-pulse">Loading requests...</div>
					</div>
				) : requestsError && !requests ? (
					<LoadError
						what="the requests"
						error={requestsError}
						onRetry={() => refetch()}
						isRetrying={isFetching}
					/>
				) : requests && requests.length > 0 ? (
					/* Request Cards Grid */
					<div className="grid gap-4" style={cardGridStyle}>
						{requests.map((request) => (
							<div
								key={request.id}
								className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden hover:shadow-lg hover:border-primary/50 transition cursor-pointer"
								onClick={() => handleOpenDetail(request)}
							>
								{/* Poster Section */}
								<div className="relative aspect-[2/3]">
									<Image
										src={
											posterUrl(request.posterPath) ??
											PLACEHOLDER_POSTER
										}
										alt={request.title}
										className="w-full h-full object-cover"
										width={500}
										height={750}
									/>
									{/* Status Badge Overlay */}
									<div className="absolute top-2 right-2">
										{getStatusBadge(request.status)}
									</div>
									{/* Media Type Badge */}
									<div className="absolute top-2 left-2">
										{getMediaTypeBadge(request.mediaType)}
									</div>
								</div>

								{/* Content Section */}
								<div className="p-4 space-y-3">
									{/* Title and Year */}
									<div>
										<h3
											className="font-semibold text-sm truncate"
											title={request.title}
										>
											{request.title}
										</h3>
										{request.year && (
											<span className="text-xs text-muted-foreground">
												{request.year}
											</span>
										)}
									</div>

									{/* Requester Info */}
									<div className="flex items-center gap-2 text-xs text-muted-foreground">
										<div className="w-6 h-6 rounded-full bg-primary/20 flex items-center justify-center">
											<User className="w-3 h-3 text-primary" />
										</div>
										<span className="truncate">
											{request.username}
										</span>
									</div>

									{/* Request Date */}
									<div className="flex items-center gap-1 text-xs text-muted-foreground">
										<Calendar className="w-3 h-3" />
										{relativeTime(request.requestedAt)}
									</div>

									{/* Request Notes Preview */}
									{request.requestNotes && (
										<div className="flex items-start gap-1 text-xs text-muted-foreground bg-muted/50 p-2 rounded">
											<MessageSquare className="w-3 h-3 mt-0.5 flex-shrink-0" />
											<span className="line-clamp-2">
												{request.requestNotes}
											</span>
										</div>
									)}

									{createdPath(request) && (
										<Link
											href={createdPath(request)!}
											onClick={(e) => e.stopPropagation()}
											className="w-full flex items-center justify-center gap-1 px-3 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition text-xs font-medium"
										>
											<ExternalLink className="w-3 h-3" />
											Open in Library
										</Link>
									)}

									{/* Action Buttons for Pending Requests */}
									{request.status === "pending" && (
										<div className="flex gap-2 pt-2">
											{canApproveRequest(request) && (
												<>
													<button
														onClick={(e) => {
															e.stopPropagation();
															approveMutation.mutate(
																{
																	request,
																},
															);
														}}
														disabled={
															approveMutation.isPending
														}
														className="flex-1 flex items-center justify-center gap-1 px-3 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 transition text-xs font-medium cursor-pointer disabled:opacity-50"
													>
														<Check className="w-3 h-3" />
														Approve
													</button>
													<button
														onClick={(e) => {
															e.stopPropagation();
															setReviewNotes("");
															setDenyTarget(
																request,
															);
														}}
														disabled={
															denyMutation.isPending
														}
														className="flex-1 flex items-center justify-center gap-1 px-3 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 transition text-xs font-medium cursor-pointer disabled:opacity-50"
													>
														<X className="w-3 h-3" />
														Deny
													</button>
												</>
											)}
											{isOwnRequest(request) &&
												!canApproveRequest(request) && (
													<button
														onClick={(e) => {
															e.stopPropagation();
															cancelMutation.mutate(
																request,
															);
														}}
														disabled={
															cancelMutation.isPending
														}
														className="flex-1 flex items-center justify-center gap-1 px-3 py-2 bg-gray-600 text-white rounded-lg hover:bg-gray-700 transition text-xs font-medium cursor-pointer disabled:opacity-50"
													>
														<XCircle className="w-3 h-3" />
														Cancel
													</button>
												)}
										</div>
									)}

									{/* Cancel Button for Own Pending Requests (when user can also approve) */}
									{request.status === "pending" &&
										isOwnRequest(request) &&
										canApproveRequest(request) && (
											<button
												onClick={(e) => {
													e.stopPropagation();
													cancelMutation.mutate(
														request,
													);
												}}
												disabled={
													cancelMutation.isPending
												}
												className="w-full flex items-center justify-center gap-1 px-3 py-2 bg-gray-600 text-white rounded-lg hover:bg-gray-700 transition text-xs font-medium cursor-pointer disabled:opacity-50"
											>
												<XCircle className="w-3 h-3" />
												Cancel My Request
											</button>
										)}
								</div>
							</div>
						))}
					</div>
				) : (
					/* Empty State */
					<div className="text-center py-16 bg-card rounded-lg border border-border">
						<Clock className="w-16 h-16 mx-auto mb-4 text-muted-foreground/50" />
						<h3 className="text-xl font-semibold mb-2">
							{statusFilter === "pending"
								? "No pending requests"
								: statusFilter === "approved"
									? "No approved requests"
									: statusFilter === "denied"
										? "No denied requests"
										: statusFilter === "cancelled"
											? "No cancelled requests"
											: "No requests found"}
						</h3>
						<p className="text-muted-foreground">
							{statusFilter === "pending"
								? "All caught up! There are no requests waiting for review."
								: "Requests will appear here once they are made."}
						</p>
					</div>
				)}
			</div>

			{/* Request Detail Modal */}
			{showDetailModal && selectedRequest && (
				<div
					className="fixed inset-0 backdrop-blur-sm bg-background/50 z-50 flex items-center justify-center p-4"
					{...detailBackdropProps}
				>
					<div className="bg-background rounded-lg max-w-2xl w-full border border-border shadow-2xl max-h-[90vh] overflow-y-auto">
						{/* Modal Header */}
						<div className="flex items-start gap-4 p-6 border-b border-border">
							<Image
								src={
									posterUrl(selectedRequest.posterPath) ??
									PLACEHOLDER_POSTER
								}
								alt={selectedRequest.title}
								className="w-24 h-36 object-cover rounded-lg shadow-md"
								width={96}
								height={144}
							/>
							<div className="flex-1">
								<div className="flex items-start justify-between gap-4">
									<div>
										<h2 className="text-2xl font-bold">
											{selectedRequest.title}
										</h2>
										{selectedRequest.year && (
											<span className="text-muted-foreground">
												({selectedRequest.year})
											</span>
										)}
									</div>
									<button
										onClick={() =>
											setShowDetailModal(false)
										}
										aria-label="Close"
										className="p-2 hover:bg-accent rounded-lg transition cursor-pointer"
									>
										<X className="w-5 h-5" />
									</button>
								</div>
								<div className="flex gap-2 mt-3">
									{getMediaTypeBadge(
										selectedRequest.mediaType,
									)}
									{getStatusBadge(selectedRequest.status)}
								</div>
							</div>
						</div>

						{/* Modal Body */}
						<div className="p-6 space-y-6">
							{/* Overview */}
							{selectedRequest.overview && (
								<div>
									<h3 className="text-sm font-semibold text-muted-foreground mb-2">
										Overview
									</h3>
									<p className="text-sm leading-relaxed">
										{selectedRequest.overview}
									</p>
								</div>
							)}

							{/* Request Info */}
							<div className="grid grid-cols-2 gap-4">
								<div className="bg-muted/50 p-4 rounded-lg">
									<h4 className="text-xs font-semibold text-muted-foreground mb-1">
										Requested By
									</h4>
									<div className="flex items-center gap-2">
										<div className="w-8 h-8 rounded-full bg-primary/20 flex items-center justify-center">
											<User className="w-4 h-4 text-primary" />
										</div>
										<span className="font-medium">
											{selectedRequest.username}
										</span>
									</div>
								</div>
								<div className="bg-muted/50 p-4 rounded-lg">
									<h4 className="text-xs font-semibold text-muted-foreground mb-1">
										Requested On
									</h4>
									<div className="font-medium">
										{new Date(
											selectedRequest.requestedAt,
										).toLocaleDateString("en-US", {
											year: "numeric",
											month: "long",
											day: "numeric",
										})}
									</div>
									<div className="text-xs text-muted-foreground">
										{relativeTime(
											selectedRequest.requestedAt,
										)}
									</div>
								</div>
							</div>

							{/* Request Notes */}
							{selectedRequest.requestNotes && (
								<div className="bg-muted/50 p-4 rounded-lg">
									<h4 className="text-xs font-semibold text-muted-foreground mb-2">
										Request Notes
									</h4>
									<p className="text-sm">
										{selectedRequest.requestNotes}
									</p>
								</div>
							)}

							{/* Review History (for non-pending requests) */}
							{selectedRequest.status !== "pending" &&
								selectedRequest.reviewedAt && (
									<div className="bg-muted/50 p-4 rounded-lg">
										<h4 className="text-xs font-semibold text-muted-foreground mb-2">
											Review History
										</h4>
										<div className="flex items-start gap-3">
											<div
												className={`w-8 h-8 rounded-full flex items-center justify-center ${
													selectedRequest.status ===
													"approved"
														? "bg-green-500/20"
														: "bg-red-500/20"
												}`}
											>
												{selectedRequest.status ===
												"approved" ? (
													<Check className="w-4 h-4 text-green-400" />
												) : (
													<X className="w-4 h-4 text-red-400" />
												)}
											</div>
											<div className="flex-1">
												<div className="font-medium">
													{selectedRequest.status ===
													"approved"
														? "Approved"
														: selectedRequest.status ===
															  "denied"
															? "Denied"
															: "Cancelled"}{" "}
													by{" "}
													<span className="text-primary">
														{selectedRequest.reviewerUsername ||
															"Unknown"}
													</span>
												</div>
												<div className="text-xs text-muted-foreground">
													{new Date(
														selectedRequest.reviewedAt,
													).toLocaleDateString(
														"en-US",
														{
															year: "numeric",
															month: "long",
															day: "numeric",
															hour: "2-digit",
															minute: "2-digit",
														},
													)}
												</div>
												{selectedRequest.reviewNotes && (
													<div className="mt-2 text-sm bg-background p-3 rounded border border-border">
														{
															selectedRequest.reviewNotes
														}
													</div>
												)}
											</div>
										</div>
									</div>
								)}

							{/* Review Notes Input (for pending requests when user can approve) */}
							{selectedRequest.status === "pending" &&
								canApproveRequest(selectedRequest) && (
									<div>
										<label className="block text-sm font-medium mb-2">
											Review Notes (optional)
										</label>
										<textarea
											value={reviewNotes}
											onChange={(e) =>
												setReviewNotes(e.target.value)
											}
											placeholder="Add notes about this decision..."
											className="w-full px-4 py-3 border border-border bg-background text-foreground rounded-lg focus:ring-2 focus:ring-primary resize-none"
											rows={3}
										/>
									</div>
								)}
						</div>

						{/* Modal Footer */}
						<div className="flex gap-3 p-6 border-t border-border">
							{selectedRequest.status === "pending" && (
								<>
									{canApproveRequest(selectedRequest) && (
										<>
											<button
												onClick={() =>
													handleApprove(
														selectedRequest,
													)
												}
												disabled={
													approveMutation.isPending
												}
												className="flex-1 flex items-center justify-center gap-2 px-6 py-3 bg-green-600 text-white rounded-lg hover:bg-green-700 transition font-medium cursor-pointer disabled:opacity-50"
											>
												<Check className="w-5 h-5" />
												{approveMutation.isPending
													? "Approving..."
													: "Approve Request"}
											</button>
											<button
												onClick={() =>
													setDenyTarget(
														selectedRequest,
													)
												}
												disabled={
													denyMutation.isPending
												}
												className="flex-1 flex items-center justify-center gap-2 px-6 py-3 bg-red-600 text-white rounded-lg hover:bg-red-700 transition font-medium cursor-pointer disabled:opacity-50"
											>
												<X className="w-5 h-5" />
												{denyMutation.isPending
													? "Denying..."
													: "Deny Request"}
											</button>
										</>
									)}
									{isOwnRequest(selectedRequest) && (
										<button
											onClick={() =>
												handleCancel(selectedRequest)
											}
											disabled={cancelMutation.isPending}
											className={`${canApproveRequest(selectedRequest) ? "w-auto" : "flex-1"} flex items-center justify-center gap-2 px-6 py-3 bg-gray-600 text-white rounded-lg hover:bg-gray-700 transition font-medium cursor-pointer disabled:opacity-50`}
										>
											<XCircle className="w-5 h-5" />
											{cancelMutation.isPending
												? "Cancelling..."
												: "Cancel Request"}
										</button>
									)}
								</>
							)}
							{createdPath(selectedRequest) && (
								<Link
									href={createdPath(selectedRequest)!}
									className="flex-1 flex items-center justify-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
								>
									<ExternalLink className="w-5 h-5" />
									Open in Library
								</Link>
							)}
							<button
								onClick={() => setShowDetailModal(false)}
								className={`${selectedRequest.status !== "pending" ? "flex-1" : ""} px-6 py-3 bg-muted text-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer`}
							>
								Close
							</button>
						</div>
					</div>
				</div>
			)}

			<ConfirmModal
				isOpen={denyTarget !== null}
				title="Deny this request?"
				message={`${denyTarget?.username} asked for ${denyTarget?.title}. They will see that it was denied.`}
				confirmText="Deny"
				variant="danger"
				onConfirm={confirmDeny}
				onCancel={() => setDenyTarget(null)}
			/>
		</div>
	);
}
