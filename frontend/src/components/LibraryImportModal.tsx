"use client";

import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { getRootFolders } from "@/lib/api/root-folders";
import type { MediaType as RootFolderType } from "@/types/root-folder";
import { apiErrorMessage } from "@/lib/apiError";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	type ImportJob,
	useLibraryImportJob,
} from "@/hooks/useLibraryImportJob";
import { mediaTypeOf, scopeLabel, useMediaTypes } from "@/lib/mediaTypes";
import { invalidateLibraryLists } from "@/lib/mediaQueries";
import { X, Folder, Upload, Check, AlertCircle, Loader2 } from "lucide-react";
import MusicImportReview, {
	isImportable,
	type MusicAlbum,
	type MusicScanResult,
} from "@/components/MusicImportReview";
import ImportJobProgress from "@/components/ImportJobProgress";
import SelectDropdown from "@/components/SelectDropdown";

// The root folder library each import type places its files in.
const ROOT_FOLDER_TYPE: Record<
	LibraryImportModalProps["mediaType"],
	RootFolderType
> = {
	movie: "movies",
	show: "shows",
	anime: "anime",
	music: "music",
};

interface LibraryImportModalProps {
	isOpen: boolean;
	onClose: () => void;
	mediaType: "movie" | "show" | "anime" | "music";
}

interface ScannedFile {
	file_path: string;
	file_name: string;
	title: string;
	year?: number;
	quality?: string;
	file_size?: number;
}

interface MediaProfileOption {
	id: number;
	name: string;
}

interface MatchedFile {
	id: number;
	title: string;
	poster_path?: string;
	scanned_file: ScannedFile;
}

export default function LibraryImportModal({
	isOpen,
	onClose,
	mediaType,
}: LibraryImportModalProps) {
	const [step, setStep] = useState<
		"setup" | "scanning" | "review" | "importing" | "complete"
	>("setup");
	const [directoryPath, setDirectoryPath] = useState("");
	const [rootFolderPath, setRootFolderPath] = useState("");
	const [copyMode, setCopyMode] = useState<"move" | "copy">("move");
	const [recursive, setRecursive] = useState(true);
	const [skipSamples, setSkipSamples] = useState(true);
	const [matchedFiles, setMatchedFiles] = useState<MatchedFile[]>([]);
	const [unmatchedFiles, setUnmatchedFiles] = useState<ScannedFile[]>([]);
	const [selectedFiles, setSelectedFiles] = useState<Set<number>>(new Set());
	const [importResults, setImportResults] = useState<any>(null);
	const [musicAlbums, setMusicAlbums] = useState<MusicAlbum[]>([]);
	const [musicSkippedCount, setMusicSkippedCount] = useState(0);
	const [selectedAlbums, setSelectedAlbums] = useState<Set<string>>(
		new Set(),
	);
	const [errorMessage, setErrorMessage] = useState<string | null>(null);
	const [mediaProfileId, setMediaProfileId] = useState<number | "">("");
	const [monitorAlbums, setMonitorAlbums] = useState(false);
	const [monitorArtists, setMonitorArtists] = useState(false);
	// The directory the music scan read, which every imported file must sit inside.
	const [scannedDirectory, setScannedDirectory] = useState("");
	const [importStopped, setImportStopped] = useState(false);
	const isMusic = mediaType === "music";
	const queryClient = useQueryClient();

	const { data: rootFolders } = useQuery({
		queryKey: ["root-folders", ROOT_FOLDER_TYPE[mediaType]],
		queryFn: () => getRootFolders(ROOT_FOLDER_TYPE[mediaType]),
		enabled: isOpen,
	});

	// Start the destination at the library's default root folder, or its first active one.
	// It is filled once, so clearing the field to type another path keeps it empty.
	const destinationFilled = useRef(false);
	useEffect(() => {
		if (destinationFilled.current || rootFolderPath || !rootFolders?.length)
			return;
		const active = rootFolders.filter((folder) => folder.isActive);
		const preferred =
			active.find((folder) => folder.isDefault) ??
			[...active].sort((a, b) => a.priority - b.priority)[0];
		if (preferred) {
			destinationFilled.current = true;
			setRootFolderPath(preferred.rootPath);
		}
	}, [rootFolders, rootFolderPath]);

	const { data: profiles } = useQuery({
		queryKey: ["media-profiles"],
		queryFn: async () => {
			const response = await api.get("/media-profiles/");
			return response.data as MediaProfileOption[];
		},
	});

	// A music scan or import runs as a background job. Its result arrives here when it ends.
	const handleJobFinished = (job: ImportJob) => {
		if (job.kind === "music_scan") {
			if (job.status === "completed") {
				const data = job.result as MusicScanResult;
				setErrorMessage(null);
				setMusicAlbums(data.albums);
				setMusicSkippedCount(data.skipped_count);
				// Select every matched album not in the library yet
				setSelectedAlbums(
					new Set(
						data.albums
							.filter(isImportable)
							.map((album) => album.key),
					),
				);
				setStep("review");
			} else {
				setErrorMessage(
					job.status === "cancelled"
						? "The scan was cancelled"
						: job.error || "The directory could not be scanned",
				);
				setStep("setup");
			}
			return;
		}
		if (job.status === "failed") {
			setErrorMessage(job.error || "The albums could not be imported");
			setStep("review");
			return;
		}
		setImportResults(job.result);
		setImportStopped(job.status === "cancelled");
		setStep("complete");
		invalidateLibraryLists(queryClient, ["artist", "album", "track"]);
	};
	const musicJob = useLibraryImportJob(handleJobFinished);

	const scanMutation = useMutation({
		mutationFn: async (data: {
			directory_path: string;
			media_type: string;
			recursive: boolean;
			skip_samples: boolean;
		}) => {
			const response = await api.post("/library-import/scan", data);
			return response.data;
		},
		onSuccess: (data) => {
			setErrorMessage(null);
			setMatchedFiles(data.matched_files);
			setUnmatchedFiles(data.unmatched_files);
			// Select all matched files by default
			const allIds = new Set<number>(
				data.matched_files.map((f: MatchedFile) => f.id),
			);
			setSelectedFiles(allIds);
			setStep("review");
		},
		onError: (error) => {
			setErrorMessage(
				apiErrorMessage(error, "The directory could not be scanned"),
			);
			setStep("setup");
		},
	});

	const musicScanMutation = useMutation({
		mutationFn: async (data: {
			directory_path: string;
			recursive: boolean;
		}) => {
			const response = await api.post("/library-import/music/scan", data);
			return response.data as { job_id: number };
		},
		onSuccess: (data) => musicJob.start(data.job_id),
		onError: (error) => {
			setErrorMessage(
				apiErrorMessage(error, "The directory could not be scanned"),
			);
			setStep("setup");
		},
	});

	const importMutation = useMutation({
		mutationFn: async (data: {
			scanned_files: MatchedFile[];
			media_type: string;
			root_folder_path: string;
			copy_mode: string;
			monitored: boolean;
			media_profile_id: number | null;
		}) => {
			const response = await api.post("/library-import/import", data);
			return response.data;
		},
		onSuccess: (data) => {
			setErrorMessage(null);
			setImportResults(data);
			setStep("complete");
			if (!isMusic) invalidateLibraryLists(queryClient, [mediaType]);
		},
		onError: (error) => {
			setErrorMessage(
				apiErrorMessage(error, "The files could not be imported"),
			);
			setStep("review");
		},
	});

	const musicImportMutation = useMutation({
		mutationFn: async (data: {
			directory_path: string;
			albums: { deezer_album_id: number; files: unknown[] }[];
			root_folder_path: string;
			copy_mode: string;
			media_profile_id: number | null;
			monitored: boolean;
			artist_monitored: boolean;
		}) => {
			const response = await api.post(
				"/library-import/music/import",
				data,
			);
			return response.data as { job_id: number };
		},
		onSuccess: (data) => musicJob.start(data.job_id),
		onError: (error) => {
			setErrorMessage(
				apiErrorMessage(error, "The albums could not be imported"),
			);
			setStep("review");
		},
	});

	const albumsToImport = musicAlbums.filter(
		(album) => album.match && selectedAlbums.has(album.key),
	);
	const albumFileCount = albumsToImport.reduce(
		(total, album) => total + album.files.length,
		0,
	);
	const selectedCount = isMusic ? albumsToImport.length : selectedFiles.size;

	const handleScan = () => {
		if (!directoryPath) return;
		setErrorMessage(null);
		setStep("scanning");
		if (isMusic) {
			setScannedDirectory(directoryPath);
			musicScanMutation.mutate({
				directory_path: directoryPath,
				recursive,
			});
			return;
		}
		scanMutation.mutate({
			directory_path: directoryPath,
			media_type: mediaType,
			recursive,
			skip_samples: skipSamples,
		});
	};

	const handleImport = () => {
		if (!rootFolderPath || selectedCount === 0) return;
		setErrorMessage(null);

		if (isMusic) {
			setStep("importing");
			musicImportMutation.mutate({
				directory_path: scannedDirectory,
				albums: albumsToImport.map((album) => ({
					deezer_album_id: album.match!.deezer_id,
					files: album.files,
				})),
				root_folder_path: rootFolderPath,
				copy_mode: copyMode,
				media_profile_id: mediaProfileId === "" ? null : mediaProfileId,
				monitored: monitorAlbums,
				artist_monitored: monitorArtists,
			});
			return;
		}

		const filesToImport = matchedFiles.filter((f) =>
			selectedFiles.has(f.id),
		);

		setStep("importing");
		importMutation.mutate({
			scanned_files: filesToImport,
			media_type: mediaType,
			root_folder_path: rootFolderPath,
			copy_mode: copyMode,
			monitored: true,
			media_profile_id: mediaProfileId === "" ? null : mediaProfileId,
		});
	};

	const toggleFileSelection = (id: number) => {
		const newSelected = new Set(selectedFiles);
		if (newSelected.has(id)) {
			newSelected.delete(id);
		} else {
			newSelected.add(id);
		}
		setSelectedFiles(newSelected);
	};

	const toggleSelectAll = () => {
		if (selectedFiles.size === matchedFiles.length) {
			setSelectedFiles(new Set());
		} else {
			setSelectedFiles(new Set(matchedFiles.map((f) => f.id)));
		}
	};

	const toggleAlbumSelection = (key: string) => {
		const nextSelected = new Set(selectedAlbums);
		if (nextSelected.has(key)) {
			nextSelected.delete(key);
		} else {
			nextSelected.add(key);
		}
		setSelectedAlbums(nextSelected);
	};

	const toggleSelectAllAlbums = () => {
		const importableKeys = musicAlbums
			.filter(isImportable)
			.map((album) => album.key);
		const allSelected = importableKeys.every((key) =>
			selectedAlbums.has(key),
		);
		setSelectedAlbums(allSelected ? new Set() : new Set(importableKeys));
	};

	// A changed match replaces the album in place and includes it in the import unless it is already in the library.
	const replaceAlbum = (changed: MusicAlbum) => {
		setMusicAlbums((albums) =>
			albums.map((album) =>
				album.key === changed.key ? changed : album,
			),
		);
		setSelectedAlbums((keys) => {
			const next = new Set(keys);
			if (isImportable(changed)) next.add(changed.key);
			else next.delete(changed.key);
			return next;
		});
	};

	const handleClose = () => {
		setStep("setup");
		setDirectoryPath("");
		setRootFolderPath("");
		setMatchedFiles([]);
		setUnmatchedFiles([]);
		setSelectedFiles(new Set());
		setImportResults(null);
		setMusicAlbums([]);
		setMusicSkippedCount(0);
		setSelectedAlbums(new Set());
		setErrorMessage(null);
		setMediaProfileId("");
		setMonitorAlbums(false);
		setMonitorArtists(false);
		setScannedDirectory("");
		setImportStopped(false);
		onClose();
	};

	const { data: mediaCatalog } = useMediaTypes();
	const backdropProps = useModalDismiss({
		onClose: handleClose,
		isOpen,
		closeOnOutsideClick: false,
		disabled:
			scanMutation.isPending ||
			importMutation.isPending ||
			musicScanMutation.isPending ||
			musicImportMutation.isPending ||
			musicJob.isActive,
	});

	if (!isOpen) return null;

	// Music is a library of artists, albums and tracks, so its label is the library's own.
	const mediaTypeLabel = isMusic
		? scopeLabel(mediaCatalog, "music")
		: mediaTypeOf(mediaCatalog, mediaType)?.scope_label;
	const profileOptions = [
		{ value: "" as number | "", label: "Default naming" },
		...(profiles ?? []).map((profile) => ({
			value: profile.id as number | "",
			label: profile.name,
		})),
	];
	const jobProblem = musicJob.pollError ?? musicJob.cancelError;

	return (
		<div
			className="fixed inset-0 z-50 flex items-center justify-center bg-black/80"
			{...backdropProps}
		>
			<div
				className={`bg-zinc-900 rounded-lg w-full ${isMusic ? "max-w-5xl" : "max-w-4xl"} max-h-[90vh] overflow-hidden flex flex-col`}
				onClick={(e) => e.stopPropagation()}
			>
				{/* Header */}
				<div className="flex items-center justify-between p-6 border-b border-zinc-800">
					<h2 className="text-2xl font-bold">
						Import {mediaTypeLabel} Library
					</h2>
					<button
						onClick={handleClose}
						disabled={musicJob.isActive}
						aria-label="Close"
						className="text-zinc-400 hover:text-white transition-colors cursor-pointer disabled:opacity-50"
					>
						<X size={24} />
					</button>
				</div>

				{/* Content */}
				<div className="flex-1 overflow-y-auto p-6">
					{errorMessage && (
						<div className="flex items-center gap-2 bg-red-900/20 border border-red-800 rounded p-4 mb-4">
							<AlertCircle
								size={20}
								className="text-red-500 shrink-0"
							/>
							<p className="text-red-500">{errorMessage}</p>
						</div>
					)}

					{/* Setup Step */}
					{step === "setup" && (
						<div className="space-y-6">
							<div>
								<label className="block text-sm font-medium mb-2">
									Source Directory
								</label>
								<div className="flex gap-2">
									<input
										type="text"
										value={directoryPath}
										onChange={(e) =>
											setDirectoryPath(e.target.value)
										}
										placeholder="/path/to/existing/media"
										className="flex-1 bg-zinc-800 border border-zinc-700 rounded px-4 py-2 focus:outline-none focus:border-blue-500"
									/>
									<button className="px-4 py-2 bg-zinc-800 border border-zinc-700 rounded hover:bg-zinc-700 transition-colors cursor-pointer">
										<Folder size={20} />
									</button>
								</div>
								<p className="text-sm text-zinc-400 mt-1">
									Directory containing your existing media
									files
								</p>
							</div>

							<div>
								<label className="block text-sm font-medium mb-2">
									Destination Root Folder
								</label>
								<div className="flex gap-2">
									<input
										type="text"
										value={rootFolderPath}
										onChange={(e) =>
											setRootFolderPath(e.target.value)
										}
										placeholder={
											isMusic
												? "/media/music"
												: "/media/movies"
										}
										className="flex-1 bg-zinc-800 border border-zinc-700 rounded px-4 py-2 focus:outline-none focus:border-blue-500"
									/>
									<button className="px-4 py-2 bg-zinc-800 border border-zinc-700 rounded hover:bg-zinc-700 transition-colors cursor-pointer">
										<Folder size={20} />
									</button>
								</div>
								<p className="text-sm text-zinc-400 mt-1">
									Where files will be organized
								</p>
							</div>

							<div>
								<label className="block text-sm font-medium mb-2">
									Media Profile
								</label>
								<SelectDropdown<number | "">
									value={mediaProfileId}
									options={profileOptions}
									onChange={setMediaProfileId}
									ariaLabel="Media Profile"
								/>
								<p className="text-sm text-zinc-400 mt-1">
									Naming formats for the organized files
								</p>
							</div>

							<div>
								<label className="block text-sm font-medium mb-2">
									File Operation
								</label>
								<div className="flex gap-4">
									<label className="flex items-center gap-2 cursor-pointer">
										<input
											type="radio"
											value="move"
											checked={copyMode === "move"}
											onChange={(e) =>
												setCopyMode(
													e.target.value as "move",
												)
											}
											className="accent-blue-500"
										/>
										<span>Move (delete original)</span>
									</label>
									<label className="flex items-center gap-2 cursor-pointer">
										<input
											type="radio"
											value="copy"
											checked={copyMode === "copy"}
											onChange={(e) =>
												setCopyMode(
													e.target.value as "copy",
												)
											}
											className="accent-blue-500"
										/>
										<span>Copy (keep original)</span>
									</label>
								</div>
							</div>

							{isMusic && (
								<div className="space-y-2">
									<label className="flex items-start gap-2 cursor-pointer">
										<input
											type="checkbox"
											checked={monitorAlbums}
											onChange={(e) =>
												setMonitorAlbums(
													e.target.checked,
												)
											}
											className="accent-blue-500 mt-1"
										/>
										<span>
											<span className="block">
												Monitor imported albums
											</span>
											<span className="block text-sm text-zinc-400">
												Albums missing tracks are
												searched for and downloaded
											</span>
										</span>
									</label>
									<label className="flex items-start gap-2 cursor-pointer">
										<input
											type="checkbox"
											checked={monitorArtists}
											onChange={(e) =>
												setMonitorArtists(
													e.target.checked,
												)
											}
											className="accent-blue-500 mt-1"
										/>
										<span>
											<span className="block">
												Monitor imported artists for new
												releases
											</span>
											<span className="block text-sm text-zinc-400">
												New albums by these artists are
												added as wanted and downloaded
											</span>
										</span>
									</label>
								</div>
							)}

							<div className="space-y-2">
								<label className="flex items-center gap-2 cursor-pointer">
									<input
										type="checkbox"
										checked={recursive}
										onChange={(e) =>
											setRecursive(e.target.checked)
										}
										className="accent-blue-500"
									/>
									<span>Scan subdirectories recursively</span>
								</label>
								{!isMusic && (
									<label className="flex items-center gap-2 cursor-pointer">
										<input
											type="checkbox"
											checked={skipSamples}
											onChange={(e) =>
												setSkipSamples(e.target.checked)
											}
											className="accent-blue-500"
										/>
										<span>
											Skip sample and trailer files
										</span>
									</label>
								)}
							</div>
						</div>
					)}

					{/* Scanning Step */}
					{step === "scanning" && (
						<div className="flex flex-col items-center justify-center py-12">
							<Loader2
								size={48}
								className="animate-spin text-blue-500 mb-4"
							/>
							<p className="text-lg">
								Scanning directory for media files...
							</p>
							<p className="text-sm text-zinc-400 mt-2">
								This may take a few minutes
							</p>
							{isMusic && (
								<ImportJobProgress job={musicJob.job} />
							)}
							{isMusic && jobProblem && (
								<p className="text-sm text-red-400 mt-3">
									{apiErrorMessage(
										jobProblem,
										"The scan progress could not be read",
									)}
								</p>
							)}
						</div>
					)}

					{/* Review Step */}
					{step === "review" && isMusic && (
						<MusicImportReview
							albums={musicAlbums}
							skippedCount={musicSkippedCount}
							selectedKeys={selectedAlbums}
							onToggle={toggleAlbumSelection}
							onToggleAll={toggleSelectAllAlbums}
							onAlbumChange={replaceAlbum}
						/>
					)}

					{step === "review" && !isMusic && (
						<div className="space-y-4">
							<div className="flex items-center justify-between">
								<div>
									<p className="text-lg font-medium">
										Found {matchedFiles.length} matched
										files
									</p>
									{unmatchedFiles.length > 0 && (
										<p className="text-sm text-yellow-500">
											{unmatchedFiles.length} files could
											not be matched
										</p>
									)}
								</div>
								<button
									onClick={toggleSelectAll}
									className="text-sm text-blue-400 hover:text-blue-300 cursor-pointer"
								>
									{selectedFiles.size === matchedFiles.length
										? "Deselect All"
										: "Select All"}
								</button>
							</div>

							<div className="space-y-2 max-h-96 overflow-y-auto">
								{matchedFiles.map((file) => (
									<div
										key={file.id}
										className="flex items-center gap-3 p-3 bg-zinc-800 rounded hover:bg-zinc-750 transition-colors cursor-pointer"
										onClick={() =>
											toggleFileSelection(file.id)
										}
									>
										<input
											type="checkbox"
											checked={selectedFiles.has(file.id)}
											onChange={() =>
												toggleFileSelection(file.id)
											}
											className="accent-blue-500"
										/>
										{file.poster_path && (
											<Image
												src={`https://image.tmdb.org/t/p/w92${file.poster_path}`}
												alt={file.title}
												className="w-12 h-18 object-cover rounded"
												width={48}
												height={72}
											/>
										)}
										<div className="flex-1 min-w-0">
											<p className="font-medium truncate">
												{file.title}
											</p>
											<p className="text-sm text-zinc-400 truncate">
												{file.scanned_file.file_name}
											</p>
											{file.scanned_file.quality && (
												<span className="text-xs text-blue-400">
													{file.scanned_file.quality}
												</span>
											)}
										</div>
									</div>
								))}
							</div>

							{unmatchedFiles.length > 0 && (
								<details className="mt-4">
									<summary className="cursor-pointer text-sm text-zinc-400 hover:text-white">
										Show unmatched files (
										{unmatchedFiles.length})
									</summary>
									<div className="mt-2 space-y-1">
										{unmatchedFiles.map((file, idx) => (
											<div
												key={idx}
												className="text-sm text-zinc-500 p-2 bg-zinc-800 rounded"
											>
												{file.file_name}
											</div>
										))}
									</div>
								</details>
							)}
						</div>
					)}

					{/* Importing Step */}
					{step === "importing" && (
						<div className="flex flex-col items-center justify-center py-12">
							<Loader2
								size={48}
								className="animate-spin text-blue-500 mb-4"
							/>
							<p className="text-lg">
								Importing{" "}
								{isMusic ? albumFileCount : selectedFiles.size}{" "}
								files...
							</p>
							<p className="text-sm text-zinc-400 mt-2">
								{copyMode === "move"
									? "Moving and organizing files"
									: "Copying and organizing files"}
							</p>
							{isMusic && musicJob.isCancelling && (
								<p className="text-sm text-yellow-500 mt-2">
									Stopping after the current album
								</p>
							)}
							{isMusic && (
								<ImportJobProgress job={musicJob.job} />
							)}
							{isMusic && jobProblem && (
								<p className="text-sm text-red-400 mt-3">
									{apiErrorMessage(
										jobProblem,
										"The import progress could not be read",
									)}
								</p>
							)}
						</div>
					)}

					{/* Complete Step */}
					{step === "complete" && importResults && (
						<div className="space-y-4">
							{importStopped && (
								<div className="flex items-center gap-2 bg-zinc-800 rounded p-4">
									<AlertCircle
										size={20}
										className="text-yellow-500 shrink-0"
									/>
									<p className="text-yellow-500">
										The import was stopped. Albums after the
										last finished one were left as they
										were.
									</p>
								</div>
							)}
							<div className="flex items-center justify-center py-6">
								<div className="text-center">
									<Check
										size={64}
										className="text-green-500 mx-auto mb-4"
									/>
									<p className="text-2xl font-bold mb-2">
										Import Complete!
									</p>
									<p className="text-zinc-400">
										Successfully imported{" "}
										{importResults.success_count} of{" "}
										{importResults.success_count +
											importResults.failed_count}{" "}
										files
									</p>
								</div>
							</div>

							{importResults.skipped_count > 0 && (
								<details className="bg-zinc-800 rounded p-4">
									<summary className="cursor-pointer text-sm text-yellow-500">
										{importResults.skipped_count} files were
										skipped
									</summary>
									<div className="mt-2 space-y-1 text-sm">
										{importResults.skipped_items.map(
											(item: any, idx: number) => (
												<div
													key={idx}
													className="text-zinc-400"
												>
													{item.file}: {item.reason}
												</div>
											),
										)}
									</div>
								</details>
							)}

							{importResults.failed_count > 0 && (
								<div className="bg-red-900/20 border border-red-800 rounded p-4">
									<div className="flex items-center gap-2 mb-2">
										<AlertCircle
											size={20}
											className="text-red-500"
										/>
										<p className="font-medium text-red-500">
											{importResults.failed_count} files
											failed to import
										</p>
									</div>
									<div className="space-y-1 text-sm">
										{importResults.failed_items.map(
											(item: any, idx: number) => (
												<div
													key={idx}
													className="text-zinc-400"
												>
													{item.file}: {item.error}
												</div>
											),
										)}
									</div>
								</div>
							)}
						</div>
					)}
				</div>

				{/* Footer */}
				<div className="flex items-center justify-end gap-3 p-6 border-t border-zinc-800">
					{step === "setup" && (
						<>
							<button
								onClick={handleClose}
								className="px-4 py-2 text-zinc-400 hover:text-white transition-colors cursor-pointer"
							>
								Cancel
							</button>
							<button
								onClick={handleScan}
								disabled={!directoryPath || !rootFolderPath}
								className="px-6 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-zinc-700 disabled:text-zinc-500 rounded transition-colors cursor-pointer"
							>
								Scan Directory
							</button>
						</>
					)}

					{step === "review" && (
						<>
							<button
								onClick={() => setStep("setup")}
								className="px-4 py-2 text-zinc-400 hover:text-white transition-colors cursor-pointer"
							>
								Back
							</button>
							<button
								onClick={handleImport}
								disabled={selectedCount === 0}
								className="px-6 py-2 bg-blue-600 hover:bg-blue-500 disabled:bg-zinc-700 disabled:text-zinc-500 rounded transition-colors cursor-pointer"
							>
								{isMusic
									? `Import ${selectedCount} Albums`
									: `Import ${selectedCount} Files`}
							</button>
						</>
					)}

					{(step === "scanning" || step === "importing") &&
						isMusic &&
						musicJob.isActive && (
							<button
								onClick={musicJob.cancel}
								disabled={musicJob.isCancelling}
								className="px-4 py-2 text-zinc-400 hover:text-white transition-colors cursor-pointer disabled:opacity-50"
							>
								{step === "scanning"
									? "Cancel Scan"
									: "Stop Import"}
							</button>
						)}

					{step === "complete" && (
						<button
							onClick={handleClose}
							className="px-6 py-2 bg-blue-600 hover:bg-blue-500 rounded transition-colors cursor-pointer"
						>
							Done
						</button>
					)}
				</div>
			</div>
		</div>
	);
}
