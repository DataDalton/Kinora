"use client";

import { useEffect, useState } from "react";
import ISO6391 from "iso-639-1";
import {
	AlertCircle,
	ArrowLeft,
	Check,
	Download,
	Loader2,
	Search,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import type {
	PlaybackMediaType,
	PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import {
	downloadSubtitle,
	searchSubtitles,
	type SubtitleSearchResult,
} from "@/lib/api/subtitles";
import { languageName } from "@/lib/playback/labels";
import { withCleanup } from "@/lib/withCleanup";

const LANGUAGE_OPTIONS: SelectOption<string>[] = ISO6391.getAllCodes()
	.map((code) => ({ value: code, label: ISO6391.getName(code) }))
	.sort((first, second) => first.label.localeCompare(second.label));

// A two letter language code for the search, from a two or three letter file code.
export function searchLanguageCode(code: string | null | undefined): string {
	if (!code) return "en";
	const lower = code.toLowerCase();
	if (ISO6391.validate(lower)) return lower;
	const name = languageName(lower);
	const twoLetter = name ? ISO6391.getCode(name) : "";
	return twoLetter || "en";
}

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

interface SubtitleSearchPanelProps {
	mediaType: PlaybackMediaType;
	mediaId: number;
	// The live playback session, which gains the downloaded track with its stream links.
	playSessionId: string | null;
	initialLanguage: string;
	onBack: () => void;
	onDownloaded: (track: PlaybackSubtitleTrack) => void;
}

type SearchState =
	| { status: "loading" }
	| { status: "done"; results: SubtitleSearchResult[] }
	| { status: "error"; message: string };

// Finds subtitles from the online providers and saves a chosen one next to the file.
export default function SubtitleSearchPanel({
	mediaType,
	mediaId,
	playSessionId,
	initialLanguage,
	onBack,
	onDownloaded,
}: SubtitleSearchPanelProps) {
	const [language, setLanguage] = useState(initialLanguage);
	const [search, setSearch] = useState<SearchState>({ status: "loading" });
	const [downloading, setDownloading] = useState<string | null>(null);
	const [downloaded, setDownloaded] = useState<string[]>([]);
	const [downloadError, setDownloadError] = useState<string | null>(null);

	useEffect(() => {
		let active = true;
		searchSubtitles({ mediaType, mediaId }, language).then(
			(results) => {
				if (active) setSearch({ status: "done", results });
			},
			(error) => {
				if (active)
					setSearch({
						status: "error",
						message: apiErrorMessage(
							error,
							"The subtitle search did not answer.",
						),
					});
			},
		);
		return () => {
			active = false;
		};
	}, [mediaType, mediaId, language]);

	const download = async (result: SubtitleSearchResult) => {
		setDownloading(result.id);
		setDownloadError(null);
		await withCleanup(
			async () => {
				try {
					const track = await downloadSubtitle(
						{ mediaType, mediaId, playSessionId },
						result.id,
					);
					setDownloaded((current) => [...current, result.id]);
					onDownloaded(track);
				} catch (error) {
					setDownloadError(
						apiErrorMessage(
							error,
							"The subtitle could not be downloaded.",
						),
					);
				}
			},
			() => {
				setDownloading(null);
			},
		);
	};

	return (
		<div className="space-y-3">
			<div className="flex items-center gap-2">
				<button
					type="button"
					onClick={onBack}
					className="p-1 rounded hover:bg-muted transition cursor-pointer"
					aria-label="Back to subtitles"
				>
					<ArrowLeft className="w-4 h-4" />
				</button>
				<h2 className="font-semibold flex items-center gap-2">
					<Search className="w-4 h-4" />
					Search online
				</h2>
			</div>
			<SelectDropdown
				value={language}
				options={LANGUAGE_OPTIONS}
				onChange={(value) => {
					setSearch({ status: "loading" });
					setLanguage(value);
				}}
				ariaLabel="Subtitle language"
				className={FIELD_CLASS}
			/>
			{search.status === "loading" && (
				<p className="flex items-center gap-2 text-sm text-muted-foreground">
					<Loader2 className="w-4 h-4 animate-spin" />
					Searching the subtitle providers
				</p>
			)}
			{search.status === "error" && (
				<p
					role="alert"
					className="flex items-start gap-2 text-sm text-destructive"
				>
					<AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
					{search.message}
				</p>
			)}
			{search.status === "done" && search.results.length === 0 && (
				<p className="text-sm text-muted-foreground">
					No subtitles found in{" "}
					{ISO6391.getName(language) || "this language"}.
				</p>
			)}
			{search.status === "done" && search.results.length > 0 && (
				<ul className="space-y-2" aria-label="Search results">
					{search.results.map((result) => {
						const isDownloading = downloading === result.id;
						const isDone = downloaded.includes(result.id);
						return (
							<li
								key={`${result.provider}-${result.id}`}
								className="flex items-start gap-2 p-2 rounded-lg bg-muted"
							>
								<div className="flex-1 min-w-0 space-y-1">
									<p
										className="text-sm font-medium truncate"
										title={result.releaseName ?? undefined}
									>
										{result.releaseName ??
											"Unnamed release"}
									</p>
									<div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
										<span>{result.provider}</span>
										{result.matchesRelease && (
											<span className="px-1.5 py-0.5 rounded bg-green-500/20 text-green-400">
												Matches this release
											</span>
										)}
										{result.forced && (
											<span className="px-1.5 py-0.5 rounded bg-background">
												Forced
											</span>
										)}
										{result.hearingImpaired && (
											<span className="px-1.5 py-0.5 rounded bg-background">
												SDH
											</span>
										)}
										{result.score !== null && (
											<span>Score {result.score}</span>
										)}
									</div>
								</div>
								<button
									type="button"
									onClick={() => void download(result)}
									disabled={downloading !== null || isDone}
									className="shrink-0 flex items-center gap-1.5 px-2 py-1 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
									aria-label={`Download ${result.releaseName ?? "subtitle"} from ${result.provider}`}
								>
									{isDownloading ? (
										<Loader2 className="w-4 h-4 animate-spin" />
									) : isDone ? (
										<Check className="w-4 h-4" />
									) : (
										<Download className="w-4 h-4" />
									)}
									{isDone ? "Added" : "Download"}
								</button>
							</li>
						);
					})}
				</ul>
			)}
			{downloadError && (
				<p role="alert" className="text-sm text-destructive">
					{downloadError}
				</p>
			)}
		</div>
	);
}
