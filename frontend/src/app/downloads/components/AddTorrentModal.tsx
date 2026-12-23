"use client";

import { useState } from "react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { AlertTriangle, X } from "lucide-react";
import { apiErrorMessage } from "@/lib/apiError";
import type { LibraryMatch } from "@/lib/api/librarySearch";
import { isMeshMalwareRefusal } from "@/lib/meshMalware";
import { downloadCategories, useMediaTypes } from "@/lib/mediaTypes";
import SelectDropdown from "@/components/SelectDropdown";
import TitlePicker from "./TitlePicker";
import type { AddTorrentInput } from "../../../types/downloads";

interface AddTorrentModalProps {
	onClose: () => void;
	onSubmit: (input: AddTorrentInput) => Promise<void>;
}

export default function AddTorrentModal({
	onClose,
	onSubmit,
}: AddTorrentModalProps) {
	const [url, setUrl] = useState("");
	// The library title the torrent belongs to. It decides the folder, profile and category.
	const [title, setTitle] = useState<LibraryMatch | null>(null);
	const [category, setCategory] = useState("");
	const [savePath, setSavePath] = useState("");
	const [submitting, setSubmitting] = useState(false);
	const { data: mediaCatalog } = useMediaTypes();
	const categoryOptions = [
		{ value: "", label: "None" },
		...downloadCategories(mediaCatalog),
	];
	const [error, setError] = useState<string | null>(null);
	// Set when the backend refused the link because mesh members reported it as malware.
	const [meshWarning, setMeshWarning] = useState(false);
	const [meshWarningConfirmed, setMeshWarningConfirmed] = useState(false);
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: false,
		disabled: submitting,
	});

	const handleSubmit = async () => {
		if (!url.trim()) {
			setError("Enter a magnet link or .torrent URL");
			return;
		}
		setSubmitting(true);
		setError(null);
		try {
			await onSubmit({
				url: url.trim(),
				...(title
					? { media_type: title.media_type, media_id: title.id }
					: {
							category: category || undefined,
							save_path: savePath.trim() || undefined,
						}),
				confirmed_mesh_warning: meshWarning && meshWarningConfirmed,
			});
			onClose();
		} catch (err: unknown) {
			if (isMeshMalwareRefusal(err)) {
				setMeshWarning(true);
				setMeshWarningConfirmed(false);
				setSubmitting(false);
				return;
			}
			setError(apiErrorMessage(err, "Failed to add torrent"));
			setSubmitting(false);
		}
	};

	return (
		<div
			className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
			{...backdropProps}
		>
			<div className="bg-card text-card-foreground rounded-lg shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto">
				<div className="flex items-center justify-between p-4 border-b border-border">
					<h2 className="text-lg font-semibold">Add Torrent</h2>
					<button
						onClick={onClose}
						className="p-1 rounded hover:bg-accent cursor-pointer"
					>
						<X className="w-5 h-5" />
					</button>
				</div>
				<div className="p-4 space-y-4">
					<div>
						<label className="block text-sm font-medium mb-1">
							Magnet link or .torrent URL
						</label>
						<textarea
							value={url}
							onChange={(e) => {
								setUrl(e.target.value);
								// The warning belongs to the link it was shown for.
								setMeshWarning(false);
								setMeshWarningConfirmed(false);
							}}
							rows={3}
							placeholder="magnet:?xt=urn:btih:..."
							className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
						/>
					</div>
					<div>
						<label
							htmlFor="add-torrent-title"
							className="block text-sm font-medium mb-1"
						>
							Library title (optional)
						</label>
						<TitlePicker
							id="add-torrent-title"
							selected={title}
							onSelect={setTitle}
						/>
						<p className="mt-1 text-xs text-muted-foreground">
							{title
								? "It downloads to this title's folder and is added to your library when it finishes."
								: "Without a title, it downloads but isn't added to your library."}
						</p>
					</div>
					{!title && (
						<div className="grid grid-cols-2 gap-3">
							<div>
								<label className="block text-sm font-medium mb-1">
									Category (optional)
								</label>
								<SelectDropdown
									value={category}
									options={categoryOptions}
									onChange={setCategory}
									ariaLabel="Category"
								/>
							</div>
							<div>
								<label className="block text-sm font-medium mb-1">
									Save path (optional)
								</label>
								<input
									value={savePath}
									onChange={(e) =>
										setSavePath(e.target.value)
									}
									placeholder="/downloads/movies"
									className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
								/>
							</div>
						</div>
					)}
					{meshWarning && (
						<div className="rounded-lg border border-destructive/50 bg-destructive/10 p-3 text-sm">
							<p className="flex items-center gap-2 font-medium text-destructive mb-1">
								<AlertTriangle className="w-4 h-4" />
								Reported as malware by mesh members
							</p>
							<p className="text-xs text-muted-foreground mb-2">
								Automatic downloads skip this torrent. The
								torrent is still validated before it downloads,
								and your choice is logged.
							</p>
							<label className="flex items-center gap-2 text-xs cursor-pointer">
								<input
									type="checkbox"
									checked={meshWarningConfirmed}
									onChange={(e) =>
										setMeshWarningConfirmed(
											e.target.checked,
										)
									}
									className="cursor-pointer"
								/>
								Download anyway
							</label>
						</div>
					)}
					{error && (
						<p className="text-sm text-destructive">{error}</p>
					)}
				</div>
				<div className="flex justify-end gap-2 p-4 border-t border-border">
					<button
						onClick={onClose}
						className="px-4 py-2 rounded-lg border border-border hover:bg-accent transition text-sm cursor-pointer"
					>
						Cancel
					</button>
					<button
						onClick={handleSubmit}
						disabled={
							submitting || (meshWarning && !meshWarningConfirmed)
						}
						className="px-4 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition text-sm disabled:opacity-50 cursor-pointer"
					>
						{submitting ? "Adding..." : "Add Torrent"}
					</button>
				</div>
			</div>
		</div>
	);
}
