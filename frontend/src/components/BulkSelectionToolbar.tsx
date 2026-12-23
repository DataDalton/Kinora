"use client";

import { useState, useRef, useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { withCleanup } from "@/lib/withCleanup";
import type { MatchingItems, MatchingTag } from "@/lib/librarySelection";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { useToast } from "@/components/toast/ToastProvider";
import RenamePreviewModal, {
	type RenamePreviewScope,
} from "@/components/RenamePreviewModal";
import {
	CheckSquare,
	Square,
	ChevronDown,
	Eye,
	EyeOff,
	Trash2,
	RefreshCw,
	HardDrive,
	Tag,
	Folder,
	X,
	AlertTriangle,
	Check,
	Minus,
} from "lucide-react";

interface BulkSelectionToolbarProps {
	mediaType: "movie" | "show" | "anime" | "album" | "artist" | "track";
	selectedIds: number[];
	onSelectionChange: (ids: number[]) => void;
	// The items on the open page, and how many the list matches over all its pages.
	pageIds: number[];
	totalCount: number;
	// Loads every item the list matches, so a selection can cover all pages.
	loadMatching: () => Promise<MatchingItems>;
	onSelectionModeToggle: () => void;
	isSelectionMode: boolean;
	onOperationComplete?: () => void;
	// Actions left out of the menu, for a media type the backend does not support them on.
	hiddenActions?: BulkAction[];
}

interface TagItem {
	id: number;
	name: string;
	color: string | null;
}

interface MediaProfile {
	id: number;
	name: string;
}

export type BulkAction =
	| "monitor"
	| "unmonitor"
	| "delete"
	| "delete-files"
	| "rename"
	| "refresh-metadata"
	| "rescan"
	| "add-tags"
	| "remove-tags"
	| "change-profile";

// What one bulk request reports. A request can succeed for some items and fail for others.
interface BulkResult {
	processed: number;
	failed: number;
	errors: string[];
}

// The values an action sends besides the items, taken when it is confirmed.
interface BulkOperation {
	action: BulkAction;
	ids: number[];
	tagIds?: number[];
	profileId?: number;
}

const MEDIA_NOUNS: Record<BulkSelectionToolbarProps["mediaType"], string[]> = {
	movie: ["movie", "movies"],
	show: ["show", "shows"],
	anime: ["anime", "anime"],
	album: ["album", "albums"],
	artist: ["artist", "artists"],
	track: ["track", "tracks"],
};

// Items sent per request. Actions that ask another service about each item or work through
// its files go in small groups, so no single request runs for minutes and progress shows.
const ITEMS_PER_REQUEST = 500;
const SLOW_ITEMS_PER_REQUEST = 10;
const SLOW_ACTIONS: BulkAction[] = [
	"refresh-metadata",
	"rescan",
	"delete-files",
];

function requestOf({ action, tagIds = [], profileId }: BulkOperation): {
	path: string;
	body: Record<string, unknown>;
} {
	switch (action) {
		case "monitor":
		case "unmonitor":
			return {
				path: "monitor",
				body: { monitored: action === "monitor" },
			};
		case "delete":
		case "delete-files":
			return {
				path: "delete",
				body: { delete_files: action === "delete-files" },
			};
		case "add-tags":
			return {
				path: "tags",
				body: { add_tags: tagIds, remove_tags: [] },
			};
		case "remove-tags":
			return {
				path: "tags",
				body: { add_tags: [], remove_tags: tagIds },
			};
		case "change-profile":
			return {
				path: "media-profile",
				body: { media_profile_id: profileId },
			};
		default:
			return { path: action, body: {} };
	}
}

// What an action did, for the message shown once it is done.
function doneMessage(
	{ action, tagIds = [] }: BulkOperation,
	items: string,
): string {
	const tags = `${tagIds.length} ${tagIds.length === 1 ? "tag" : "tags"}`;
	switch (action) {
		case "monitor":
			return `Monitoring ${items}`;
		case "unmonitor":
			return `Stopped monitoring ${items}`;
		case "delete":
			return `Removed ${items} from the library`;
		case "delete-files":
			return `Deleted ${items} from disk`;
		case "refresh-metadata":
			return `Refreshed the metadata of ${items}`;
		case "rescan":
			return `Rescanned the files of ${items}`;
		case "add-tags":
			return `Added ${tags} to ${items}`;
		case "remove-tags":
			return `Removed ${tags} from ${items}`;
		case "change-profile":
			return `Changed the media profile of ${items}`;
		default:
			return `Updated ${items}`;
	}
}

export default function BulkSelectionToolbar({
	mediaType,
	selectedIds,
	onSelectionChange,
	pageIds,
	totalCount,
	loadMatching,
	onSelectionModeToggle,
	isSelectionMode,
	onOperationComplete,
	hiddenActions = [],
}: BulkSelectionToolbarProps) {
	const toast = useToast();
	const itemCount = (count: number) =>
		`${count.toLocaleString()} ${MEDIA_NOUNS[mediaType][count === 1 ? 0 : 1]}`;
	const [isActionsOpen, setIsActionsOpen] = useState(false);
	const [showConfirmModal, setShowConfirmModal] = useState(false);
	const [pendingAction, setPendingAction] = useState<BulkAction | null>(null);
	const [showTagSelector, setShowTagSelector] = useState(false);
	const [showProfileSelector, setShowProfileSelector] = useState(false);
	const [showSelectByTagDropdown, setShowSelectByTagDropdown] =
		useState(false);
	// The tags among everything the list matches, loaded each time the menu opens.
	const [matchingTags, setMatchingTags] = useState<MatchingTag[] | null>(
		null,
	);
	const [isSelectingAll, setIsSelectingAll] = useState(false);
	const [selectedTagIds, setSelectedTagIds] = useState<number[]>([]);
	const [selectedProfileId, setSelectedProfileId] = useState<number | null>(
		null,
	);
	// Rename opens a preview of the selected items. The ids are captured when it opens.
	const [renameScope, setRenameScope] = useState<RenamePreviewScope | null>(
		null,
	);
	const [operationProgress, setOperationProgress] = useState<{
		current: number;
		total: number;
		message: string;
	} | null>(null);

	const confirmBackdropProps = useModalDismiss({
		onClose: () => {
			setShowConfirmModal(false);
			setPendingAction(null);
		},
		isOpen: showConfirmModal,
		closeOnOutsideClick: true,
	});

	const tagSelectorBackdropProps = useModalDismiss({
		onClose: () => {
			setShowTagSelector(false);
			setPendingAction(null);
			setSelectedTagIds([]);
		},
		isOpen: showTagSelector,
		closeOnOutsideClick: true,
	});

	const profileSelectorBackdropProps = useModalDismiss({
		onClose: () => {
			setShowProfileSelector(false);
			setPendingAction(null);
			setSelectedProfileId(null);
		},
		isOpen: showProfileSelector,
		closeOnOutsideClick: true,
	});

	const actionsRef = useRef<HTMLDivElement>(null);
	const selectByTagRef = useRef<HTMLDivElement>(null);
	const queryClient = useQueryClient();

	const { data: tags } = useQuery({
		queryKey: ["tags"],
		queryFn: async () => {
			const response = await api.get("/tags/");
			return response.data as TagItem[];
		},
		enabled: showTagSelector,
	});

	const clearSelection = () => onSelectionChange([]);
	const selectPage = () =>
		onSelectionChange([...new Set([...selectedIds, ...pageIds])]);

	const selectAll = async () => {
		setIsSelectingAll(true);
		await withCleanup(
			async () => {
				try {
					onSelectionChange((await loadMatching()).ids);
				} catch (error) {
					toast.error("Couldn't select everything", {
						description: apiErrorMessage(
							error,
							"The list could not be loaded. Try again.",
						),
					});
				}
			},
			() => setIsSelectingAll(false),
		);
	};

	const toggleTagMenu = async () => {
		if (showSelectByTagDropdown) {
			setShowSelectByTagDropdown(false);
			return;
		}
		setMatchingTags(null);
		setShowSelectByTagDropdown(true);
		try {
			setMatchingTags((await loadMatching()).tags);
		} catch (error) {
			setShowSelectByTagDropdown(false);
			toast.error("Couldn't load the tags", {
				description: apiErrorMessage(error, "Try again."),
			});
		}
	};

	const handleSelectByTag = (tag: MatchingTag) => {
		onSelectionChange(tag.ids);
		setShowSelectByTagDropdown(false);
	};

	const { data: profiles } = useQuery({
		queryKey: ["media-profiles"],
		queryFn: async () => {
			const response = await api.get("/media-profiles/");
			return response.data as MediaProfile[];
		},
		enabled: showProfileSelector,
	});

	useEffect(() => {
		const handleClickOutside = (event: MouseEvent) => {
			if (
				actionsRef.current &&
				!actionsRef.current.contains(event.target as Node)
			) {
				setIsActionsOpen(false);
			}
			if (
				selectByTagRef.current &&
				!selectByTagRef.current.contains(event.target as Node)
			) {
				setShowSelectByTagDropdown(false);
			}
		};

		document.addEventListener("mousedown", handleClickOutside);
		return () =>
			document.removeEventListener("mousedown", handleClickOutside);
	}, []);

	const bulkMutation = useMutation({
		mutationFn: async (operation: BulkOperation): Promise<BulkResult> => {
			const { path, body } = requestOf(operation);
			const size = SLOW_ACTIONS.includes(operation.action)
				? SLOW_ITEMS_PER_REQUEST
				: ITEMS_PER_REQUEST;
			const result: BulkResult = { processed: 0, failed: 0, errors: [] };
			for (let start = 0; start < operation.ids.length; start += size) {
				const ids = operation.ids.slice(start, start + size);
				setOperationProgress({
					current: start,
					total: operation.ids.length,
					message: getActionProgressMessage(operation.action),
				});
				try {
					const { data } = await api.post(
						`/bulk/${mediaType}/${path}`,
						{ ids, ...body },
					);
					result.processed += data.processed;
					result.failed += data.failed;
					result.errors.push(...data.errors);
				} catch (error) {
					// The first request failing means nothing was changed. After that, the
					// items already done are reported beside the ones that were not reached.
					if (result.processed === 0) throw error;
					result.failed += operation.ids.length - start;
					result.errors.push(apiErrorMessage(error, "Try again."));
					break;
				}
			}
			return result;
		},
		onSuccess: (result, operation) => {
			queryClient.invalidateQueries({ queryKey: ["tags"] });
			if (result.failed === 0) {
				toast.success(
					doneMessage(operation, itemCount(result.processed)),
				);
			} else if (result.processed > 0) {
				toast.warning(
					doneMessage(operation, itemCount(result.processed)),
					{
						description: `${itemCount(result.failed)} could not be changed. ${result.errors[0] ?? ""}`,
					},
				);
			} else {
				toast.error(`Couldn't change ${itemCount(result.failed)}`, {
					description: result.errors[0],
				});
				return;
			}
			clearSelection();
			onOperationComplete?.();
		},
		// The selection stays, so the action can be tried again.
		onError: (error, { ids }) => {
			toast.error(`Couldn't change ${itemCount(ids.length)}`, {
				description: apiErrorMessage(error, "Try again."),
			});
		},
		onSettled: () => setOperationProgress(null),
	});

	const getActionProgressMessage = (action: BulkAction): string => {
		switch (action) {
			case "monitor":
				return "Monitoring items...";
			case "unmonitor":
				return "Unmonitoring items...";
			case "delete":
				return "Removing from library...";
			case "delete-files":
				return "Deleting files...";
			case "rename":
				return "Renaming files...";
			case "refresh-metadata":
				return "Refreshing metadata...";
			case "rescan":
				return "Rescanning files...";
			case "add-tags":
				return "Adding tags...";
			case "remove-tags":
				return "Removing tags...";
			case "change-profile":
				return "Changing media profile...";
			default:
				return "Processing...";
		}
	};

	const handleAction = (action: BulkAction) => {
		setIsActionsOpen(false);

		if (action === "delete" || action === "delete-files") {
			setPendingAction(action);
			setShowConfirmModal(true);
			return;
		}

		if (action === "add-tags" || action === "remove-tags") {
			setPendingAction(action);
			setShowTagSelector(true);
			return;
		}

		if (action === "change-profile") {
			setPendingAction(action);
			setShowProfileSelector(true);
			return;
		}

		if (action === "rename") {
			setRenameScope({
				previewEndpoint: `/bulk/${mediaType}/rename/preview`,
				previewBody: { ids: [...selectedIds] },
				applyEndpoint: `/bulk/${mediaType}/rename`,
			});
			return;
		}

		bulkMutation.mutate({ action, ids: selectedIds });
	};

	const confirmAction = () => {
		if (pendingAction) {
			bulkMutation.mutate({ action: pendingAction, ids: selectedIds });
		}
		setShowConfirmModal(false);
		setPendingAction(null);
	};

	const confirmTagAction = () => {
		if (pendingAction && selectedTagIds.length > 0) {
			bulkMutation.mutate({
				action: pendingAction,
				ids: selectedIds,
				tagIds: selectedTagIds,
			});
		}
		setShowTagSelector(false);
		setPendingAction(null);
		setSelectedTagIds([]);
	};

	const confirmProfileAction = () => {
		if (pendingAction && selectedProfileId) {
			bulkMutation.mutate({
				action: pendingAction,
				ids: selectedIds,
				profileId: selectedProfileId,
			});
		}
		setShowProfileSelector(false);
		setPendingAction(null);
		setSelectedProfileId(null);
	};

	const allActions: {
		id: BulkAction;
		label: string;
		icon: React.ReactNode;
		destructive?: boolean;
	}[] = [
		{
			id: "monitor",
			label: "Monitor Selected",
			icon: <Eye className="w-4 h-4" />,
		},
		{
			id: "unmonitor",
			label: "Unmonitor Selected",
			icon: <EyeOff className="w-4 h-4" />,
		},
		{
			id: "refresh-metadata",
			label: "Refresh Metadata",
			icon: <RefreshCw className="w-4 h-4" />,
		},
		{
			id: "rescan",
			label: "Rescan Files",
			icon: <HardDrive className="w-4 h-4" />,
		},
		{
			id: "rename",
			label: "Rename Files",
			icon: <Folder className="w-4 h-4" />,
		},
		{
			id: "add-tags",
			label: "Add Tags",
			icon: <Tag className="w-4 h-4" />,
		},
		{
			id: "remove-tags",
			label: "Remove Tags",
			icon: <Tag className="w-4 h-4" />,
		},
		{
			id: "change-profile",
			label: "Change Media Profile",
			icon: <Folder className="w-4 h-4" />,
		},
		{
			id: "delete",
			label: "Remove from Library",
			icon: <Trash2 className="w-4 h-4" />,
			destructive: true,
		},
		{
			id: "delete-files",
			label: "Delete from Disk",
			icon: <Trash2 className="w-4 h-4" />,
			destructive: true,
		},
	];
	const actions = allActions.filter(
		(action) => !hiddenActions.includes(action.id),
	);

	const allSelected = totalCount > 0 && selectedIds.length >= totalCount;
	const someSelected = selectedIds.length > 0 && !allSelected;
	const pageSelected = pageIds.every((id) => selectedIds.includes(id));

	return (
		<>
			<div className="flex flex-wrap items-center gap-3 p-3 bg-muted/50 rounded-lg border border-border">
				<button
					onClick={onSelectionModeToggle}
					className={`flex items-center gap-2 px-3 py-1.5 rounded-lg transition text-sm font-medium cursor-pointer ${
						isSelectionMode
							? "bg-primary text-primary-foreground"
							: "bg-muted hover:bg-muted/80"
					}`}
				>
					{isSelectionMode ? (
						<CheckSquare className="w-4 h-4" />
					) : (
						<Square className="w-4 h-4" />
					)}
					Select
				</button>

				{isSelectionMode && (
					<>
						<div className="h-6 w-px bg-border" />

						{/* With more than one page, the open page can be selected on its own. */}
						{totalCount > pageIds.length && (
							<button
								onClick={selectPage}
								disabled={pageSelected}
								className="flex items-center gap-2 px-3 py-1.5 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
							>
								<Check className="w-4 h-4" />
								Select Page
							</button>
						)}

						<button
							onClick={allSelected ? clearSelection : selectAll}
							disabled={isSelectingAll || totalCount === 0}
							className="flex items-center gap-2 px-3 py-1.5 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
						>
							{isSelectingAll ? (
								<div className="w-4 h-4 border-2 border-primary border-t-transparent rounded-full animate-spin" />
							) : allSelected || someSelected ? (
								<Minus className="w-4 h-4" />
							) : (
								<Check className="w-4 h-4" />
							)}
							{allSelected
								? "Deselect All"
								: `Select All (${totalCount.toLocaleString()})`}
						</button>

						{/* Tracks carry no tags, so they hide the tag actions and this menu. */}
						{!hiddenActions.includes("add-tags") && (
							<div className="relative" ref={selectByTagRef}>
								<button
									onClick={toggleTagMenu}
									aria-expanded={showSelectByTagDropdown}
									className="flex items-center gap-2 px-3 py-1.5 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
								>
									<Tag className="w-4 h-4" />
									Select by Tag
									<ChevronDown
										className={`w-4 h-4 transition-transform ${showSelectByTagDropdown ? "rotate-180" : ""}`}
									/>
								</button>

								{showSelectByTagDropdown && (
									<div className="absolute z-20 mt-2 w-56 bg-background rounded-lg border border-border shadow-xl">
										<div className="p-1 max-h-60 overflow-y-auto">
											{!matchingTags?.length && (
												<p className="text-sm text-muted-foreground text-center py-4">
													{matchingTags
														? "Nothing here has a tag"
														: "Loading tags..."}
												</p>
											)}
											{matchingTags?.map((tag) => (
												<button
													key={tag.id}
													onClick={() =>
														handleSelectByTag(tag)
													}
													className="w-full flex items-center gap-2 px-3 py-2 rounded-lg hover:bg-muted transition text-sm text-left cursor-pointer"
												>
													<span
														className="w-3 h-3 rounded-full flex-shrink-0"
														style={{
															backgroundColor:
																tag.color ||
																"#6b7280",
														}}
													/>
													<span className="flex-1">
														{tag.name}
													</span>
													<span className="text-xs text-muted-foreground">
														{tag.ids.length}
													</span>
												</button>
											))}
										</div>
									</div>
								)}
							</div>
						)}

						{selectedIds.length > 0 && (
							<>
								<span className="text-sm text-muted-foreground">
									{selectedIds.length.toLocaleString()} of{" "}
									{Math.max(
										totalCount,
										selectedIds.length,
									).toLocaleString()}{" "}
									selected
								</span>

								<div className="h-6 w-px bg-border" />

								<div className="relative" ref={actionsRef}>
									<button
										onClick={() =>
											setIsActionsOpen(!isActionsOpen)
										}
										disabled={bulkMutation.isPending}
										className="flex items-center gap-2 px-3 py-1.5 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition text-sm font-medium cursor-pointer"
									>
										{bulkMutation.isPending ? (
											<div className="w-4 h-4 border-2 border-primary-foreground border-t-transparent rounded-full animate-spin" />
										) : (
											<>
												Actions
												<ChevronDown
													className={`w-4 h-4 transition-transform ${isActionsOpen ? "rotate-180" : ""}`}
												/>
											</>
										)}
									</button>

									{isActionsOpen && (
										<div className="absolute z-20 mt-2 w-56 bg-background rounded-lg border border-border shadow-xl">
											<div className="p-1">
												{actions.map(
													(action, index) => (
														<div key={action.id}>
															{index ===
																actions.length -
																	2 && (
																<div className="my-1 border-t border-border" />
															)}
															<button
																onClick={() =>
																	handleAction(
																		action.id,
																	)
																}
																className={`w-full flex items-center gap-2 px-3 py-2 rounded-lg transition text-sm text-left cursor-pointer ${
																	action.destructive
																		? "text-destructive hover:bg-destructive/10"
																		: "hover:bg-muted"
																}`}
															>
																{action.icon}
																{action.label}
															</button>
														</div>
													),
												)}
											</div>
										</div>
									)}
								</div>

								<button
									onClick={clearSelection}
									className="p-1.5 hover:bg-muted rounded-lg transition cursor-pointer"
									title="Clear selection"
								>
									<X className="w-4 h-4" />
								</button>
							</>
						)}
					</>
				)}

				{operationProgress && (
					<div className="flex items-center gap-2 ml-auto text-sm text-muted-foreground">
						<div className="w-4 h-4 border-2 border-primary border-t-transparent rounded-full animate-spin" />
						<span>
							{operationProgress.message}
							{operationProgress.current > 0 &&
								` ${operationProgress.current.toLocaleString()} of ${operationProgress.total.toLocaleString()}`}
						</span>
					</div>
				)}
			</div>

			{showConfirmModal && (
				<div className="fixed inset-0 z-50 flex items-center justify-center">
					<div
						className="absolute inset-0 bg-black/60 backdrop-blur-sm"
						{...confirmBackdropProps}
					/>
					<div className="relative bg-background rounded-xl border border-border shadow-2xl w-full max-w-md mx-4 p-6">
						<div className="flex items-center gap-3 mb-4">
							<div className="p-2 bg-destructive/20 rounded-lg">
								<AlertTriangle className="w-6 h-6 text-destructive" />
							</div>
							<h3 className="text-lg font-semibold">
								{pendingAction === "delete-files"
									? "Delete Files?"
									: "Remove from Library?"}
							</h3>
						</div>
						<p className="text-muted-foreground mb-6">
							{pendingAction === "delete-files"
								? `This will permanently delete ${itemCount(selectedIds.length)} from disk. This action cannot be undone.`
								: `This will remove ${itemCount(selectedIds.length)} from your library. Files will remain on disk.`}
						</p>
						<div className="flex justify-end gap-3">
							<button
								onClick={() => {
									setShowConfirmModal(false);
									setPendingAction(null);
								}}
								className="px-4 py-2 text-sm font-medium hover:bg-muted rounded-lg transition cursor-pointer"
							>
								Cancel
							</button>
							<button
								onClick={confirmAction}
								className="px-4 py-2 bg-destructive text-destructive-foreground text-sm font-medium rounded-lg hover:bg-destructive/90 transition cursor-pointer"
							>
								{pendingAction === "delete-files"
									? "Delete Files"
									: "Remove"}
							</button>
						</div>
					</div>
				</div>
			)}

			{showTagSelector && (
				<div className="fixed inset-0 z-50 flex items-center justify-center">
					<div
						className="absolute inset-0 bg-black/60 backdrop-blur-sm"
						{...tagSelectorBackdropProps}
					/>
					<div className="relative bg-background rounded-xl border border-border shadow-2xl w-full max-w-md mx-4 p-6">
						<div className="flex items-center gap-3 mb-4">
							<div className="p-2 bg-primary/20 rounded-lg">
								<Tag className="w-6 h-6 text-primary" />
							</div>
							<h3 className="text-lg font-semibold">
								{pendingAction === "add-tags"
									? "Add Tags"
									: "Remove Tags"}
							</h3>
						</div>
						<p className="text-muted-foreground mb-4">
							Select tags to{" "}
							{pendingAction === "add-tags"
								? "add to"
								: "remove from"}{" "}
							{itemCount(selectedIds.length)}
						</p>
						<div className="max-h-60 overflow-y-auto mb-6 space-y-1">
							{tags?.map((tag) => (
								<button
									key={tag.id}
									onClick={() => {
										setSelectedTagIds((prev) =>
											prev.includes(tag.id)
												? prev.filter(
														(id) => id !== tag.id,
													)
												: [...prev, tag.id],
										);
									}}
									className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg transition text-left cursor-pointer ${
										selectedTagIds.includes(tag.id)
											? "bg-primary/20"
											: "hover:bg-muted"
									}`}
								>
									<span
										className="w-3 h-3 rounded-full flex-shrink-0"
										style={{
											backgroundColor:
												tag.color || "#6b7280",
										}}
									/>
									<span className="flex-1">{tag.name}</span>
									{selectedTagIds.includes(tag.id) && (
										<Check className="w-4 h-4 text-primary" />
									)}
								</button>
							))}
							{(!tags || tags.length === 0) && (
								<p className="text-sm text-muted-foreground text-center py-4">
									No tags available
								</p>
							)}
						</div>
						<div className="flex justify-end gap-3">
							<button
								onClick={() => {
									setShowTagSelector(false);
									setPendingAction(null);
									setSelectedTagIds([]);
								}}
								className="px-4 py-2 text-sm font-medium hover:bg-muted rounded-lg transition cursor-pointer"
							>
								Cancel
							</button>
							<button
								onClick={confirmTagAction}
								disabled={selectedTagIds.length === 0}
								className="px-4 py-2 bg-primary text-primary-foreground text-sm font-medium rounded-lg hover:bg-primary/90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
							>
								{pendingAction === "add-tags"
									? "Add Tags"
									: "Remove Tags"}
							</button>
						</div>
					</div>
				</div>
			)}

			{showProfileSelector && (
				<div className="fixed inset-0 z-50 flex items-center justify-center">
					<div
						className="absolute inset-0 bg-black/60 backdrop-blur-sm"
						{...profileSelectorBackdropProps}
					/>
					<div className="relative bg-background rounded-xl border border-border shadow-2xl w-full max-w-md mx-4 p-6">
						<div className="flex items-center gap-3 mb-4">
							<div className="p-2 bg-primary/20 rounded-lg">
								<Folder className="w-6 h-6 text-primary" />
							</div>
							<h3 className="text-lg font-semibold">
								Change Media Profile
							</h3>
						</div>
						<p className="text-muted-foreground mb-4">
							Select a media profile for{" "}
							{itemCount(selectedIds.length)}
						</p>
						<div className="max-h-60 overflow-y-auto mb-6 space-y-1">
							{profiles?.map((profile) => (
								<button
									key={profile.id}
									onClick={() =>
										setSelectedProfileId(profile.id)
									}
									className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg transition text-left cursor-pointer ${
										selectedProfileId === profile.id
											? "bg-primary/20"
											: "hover:bg-muted"
									}`}
								>
									<Folder className="w-4 h-4 text-muted-foreground" />
									<span className="flex-1">
										{profile.name}
									</span>
									{selectedProfileId === profile.id && (
										<Check className="w-4 h-4 text-primary" />
									)}
								</button>
							))}
							{(!profiles || profiles.length === 0) && (
								<p className="text-sm text-muted-foreground text-center py-4">
									No media profiles available
								</p>
							)}
						</div>
						<div className="flex justify-end gap-3">
							<button
								onClick={() => {
									setShowProfileSelector(false);
									setPendingAction(null);
									setSelectedProfileId(null);
								}}
								className="px-4 py-2 text-sm font-medium hover:bg-muted rounded-lg transition cursor-pointer"
							>
								Cancel
							</button>
							<button
								onClick={confirmProfileAction}
								disabled={!selectedProfileId}
								className="px-4 py-2 bg-primary text-primary-foreground text-sm font-medium rounded-lg hover:bg-primary/90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
							>
								Change Profile
							</button>
						</div>
					</div>
				</div>
			)}

			<RenamePreviewModal
				isOpen={renameScope !== null}
				title="Rename Files"
				description={`Preview of the new names for ${itemCount(((renameScope?.previewBody?.ids as number[]) ?? []).length)}. Nothing is moved until the rename is confirmed.`}
				scope={renameScope}
				onClose={() => setRenameScope(null)}
				onApplied={() => {
					clearSelection();
					onOperationComplete?.();
				}}
			/>
		</>
	);
}
