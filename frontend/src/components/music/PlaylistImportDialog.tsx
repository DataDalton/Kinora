"use client";

import { useState, type ChangeEvent, type FormEvent } from "react";
import Link from "next/link";
import { FileUp, Loader2, X } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	importPlaylist,
	type ImportResult,
	type PlaylistVisibility,
} from "@/lib/api/musicLibrary";
import { VISIBILITY_OPTIONS } from "./PlaylistEditor";

const FIELD_CLASS =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";
const DROPDOWN_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

// The file name without its folder and extension.
export function playlistNameFromFile(fileName: string): string {
	const base = fileName.split(/[\\/]/).pop() ?? fileName;
	return base.replace(/\.m3u8?$/i, "").trim();
}

// Reads an M3U or M3U8 file, matches its lines against the library by path and by title and
// artist, and lists the lines that matched nothing.
export default function PlaylistImportDialog({
	onClose,
	onImported,
}: {
	onClose: () => void;
	onImported: () => void;
}) {
	const [name, setName] = useState("");
	const [content, setContent] = useState("");
	const [fileName, setFileName] = useState<string | null>(null);
	const [visibility, setVisibility] = useState<PlaylistVisibility>("private");
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [result, setResult] = useState<ImportResult | null>(null);
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: result !== null,
		disabled: busy,
	});

	const readFile = async (event: ChangeEvent<HTMLInputElement>) => {
		const file = event.target.files?.[0];
		if (!file) return;
		setFileName(file.name);
		setContent(await file.text());
		if (!name.trim()) setName(playlistNameFromFile(file.name));
	};

	const submit = async (event: FormEvent) => {
		event.preventDefault();
		if (!name.trim() || !content.trim()) {
			setError("Choose a playlist file and give it a name.");
			return;
		}
		setBusy(true);
		setError(null);
		try {
			const imported = await importPlaylist(
				name.trim(),
				content,
				visibility,
			);
			setResult(imported);
			onImported();
		} catch (cause) {
			setError(apiErrorMessage(cause, "The playlist could not be read."));
		} finally {
			setBusy(false);
		}
	};

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Import a playlist"
				className="bg-background rounded-lg w-full border border-border shadow-2xl p-6 space-y-4 flex flex-col"
				style={{ maxWidth: 640, maxHeight: "90vh" }}
			>
				<div className="flex items-center gap-3">
					<FileUp className="w-6 h-6 text-primary" />
					<h2 className="text-xl font-bold flex-1">
						Import a playlist
					</h2>
					<button
						type="button"
						onClick={onClose}
						aria-label="Close"
						className="p-2 rounded-full hover:bg-muted transition cursor-pointer"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				{result ? (
					<div className="space-y-3 overflow-y-auto">
						<p role="status" className="font-medium">
							{result.matched === 1
								? "1 song matched."
								: `${result.matched} songs matched.`}{" "}
							{result.unmatched.length === 0
								? "Every line found a song."
								: result.unmatched.length === 1
									? "1 line found no song."
									: `${result.unmatched.length} lines found no song.`}
						</p>
						{result.unmatched.length > 0 && (
							<ul
								aria-label="Lines without a match"
								className="space-y-1 text-sm p-3 rounded-lg border border-border bg-card overflow-y-auto"
								style={{ maxHeight: 320 }}
							>
								{result.unmatched.map((line) => (
									<li
										key={line.line}
										className="flex gap-3 min-w-0"
									>
										<span className="w-12 text-right text-muted-foreground font-mono flex-shrink-0">
											{line.line}
										</span>
										<span className="min-w-0 break-all">
											{line.artist || line.title
												? [line.artist, line.title]
														.filter(Boolean)
														.join(" - ")
												: line.path}
											{(line.artist || line.title) &&
												line.path && (
													<span className="block text-xs text-muted-foreground">
														{line.path}
													</span>
												)}
										</span>
									</li>
								))}
							</ul>
						)}
						<div className="flex gap-3 justify-end">
							<button
								type="button"
								onClick={onClose}
								className="px-6 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
							>
								Close
							</button>
							<Link
								href={`/music/playlists/${result.playlist.id}`}
								className="px-6 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition"
							>
								Open playlist
							</Link>
						</div>
					</div>
				) : (
					<form onSubmit={submit} className="space-y-4">
						<label className="block space-y-1">
							<span className="text-sm font-medium">
								M3U or M3U8 file
							</span>
							<input
								type="file"
								accept=".m3u,.m3u8,audio/x-mpegurl,application/vnd.apple.mpegurl"
								onChange={readFile}
								className={FIELD_CLASS}
							/>
						</label>
						{fileName && (
							<p className="text-xs text-muted-foreground">
								{fileName}
							</p>
						)}
						<label className="block space-y-1">
							<span className="text-sm font-medium">Name</span>
							<input
								value={name}
								onChange={(event) =>
									setName(event.target.value)
								}
								maxLength={200}
								className={FIELD_CLASS}
							/>
						</label>
						<div className="space-y-1">
							<span className="text-sm font-medium">
								Who can use it
							</span>
							<SelectDropdown
								value={visibility}
								options={VISIBILITY_OPTIONS}
								onChange={setVisibility}
								ariaLabel="Who can use it"
								className={DROPDOWN_CLASS}
							/>
						</div>
						{error && (
							<p
								role="alert"
								className="text-sm text-destructive"
							>
								{error}
							</p>
						)}
						<div className="flex gap-3 justify-end">
							<button
								type="button"
								onClick={onClose}
								className="px-6 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
							>
								Cancel
							</button>
							<button
								type="submit"
								disabled={busy}
								className="flex items-center gap-2 px-6 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 cursor-pointer transition disabled:opacity-50"
							>
								{busy && (
									<Loader2 className="w-4 h-4 animate-spin" />
								)}
								Import
							</button>
						</div>
					</form>
				)}
			</div>
		</div>
	);
}
