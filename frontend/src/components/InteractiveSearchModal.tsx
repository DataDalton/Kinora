"use client";

import { useState, useEffect, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { invalidateMediaItem } from "@/lib/mediaQueries";
import {
	X,
	Search,
	Download,
	Loader2,
	HardDrive,
	Users,
	Clock,
	Filter,
	SortAsc,
	SortDesc,
	ChevronDown,
	User,
	ShieldCheck,
	ShieldAlert,
	AlertTriangle,
	CircleSlash,
	Network,
	BadgeCheck,
	Gauge,
	Microscope,
	Link2,
	Captions,
	UserPlus,
} from "lucide-react";
import { useToast } from "@/components/toast/ToastProvider";
import { usePermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import SelectDropdown from "@/components/SelectDropdown";
import { getValidationPreview } from "@/lib/api/downloads";
import {
	MeshConfirmations,
	MeshMalwareReport,
	MeshReleaseOrigin,
	MeshReleaseReputation,
	MeshReputationEntry,
	MeshSpeedHint,
	MeshSubtitleFact,
	MeshTitleMatchHint,
	MeshTruthHint,
} from "@/types/mesh";
import { formatBytes, formatDuration, formatSpeed } from "@/lib/format";
import { isMeshMalwareRefusal } from "@/lib/meshMalware";
import {
	reputationText,
	useAddTrustedUploader,
} from "@/components/settings/mesh/MeshSuggestionsCard";
import { withCleanup } from "@/lib/withCleanup";

interface TorrentResult {
	title: string;
	size: number;
	seeders: number;
	leechers: number;
	quality: string;
	source: string;
	indexer: string;
	indexer_page_url: string;
	torrent_url: string;
	magnet_link: string;
	info_hash: string;
	upload_date: string;
	uploader: string;
	// True when the row came from the local release index rather than the live sweep.
	from_cache?: boolean;
	// When the index last confirmed this release on its indexer (ISO timestamp).
	last_seen_at?: string;
	// Trust details from the backend. trust_category is null for unverified uploaders.
	uploader_badge?: string | null;
	origin_sites?: string[];
	trust_category?: string | null;
	trust_label?: string;
	// False when the profile's safety template does not allow the release.
	allowed_by_template?: boolean;
	template_reason?: string | null;
	// Set when other mesh members reported the torrent as malware.
	mesh_malware?: MeshMalwareReport | null;
	// True when mesh members reported the torrent dead and no seeders were seen since.
	mesh_dead?: boolean;
	// Set when the release is known only from mesh members, with the site the member named.
	mesh_origin?: MeshReleaseOrigin | null;
	// Set when the seeders shown come from a tracker seeder refresh newer than the listing.
	tracker_seen_at?: string | null;
	// How many other members imported the release for this item, or found it failed or wrong.
	mesh_confirm?: MeshConfirmations | null;
	// How fast other members downloaded the release.
	mesh_speed?: MeshSpeedHint | null;
	// What members agree the files hold, and where the title claims something else.
	mesh_truth?: MeshTruthHint | null;
	// How many members matched this release name to the searched item by hand.
	mesh_title_match?: MeshTitleMatchHint | null;
	// Subtitles members matched to the release.
	mesh_subtitles?: MeshSubtitleFact[] | null;
	// The mesh reputation of the uploader and the release group.
	mesh_reputation?: MeshReleaseReputation | null;
	release_group?: string;
}

// The tooltip for the subtitle facts of a release, one line per subtitle.
function meshSubtitlesTitle(facts: MeshSubtitleFact[]): string {
	return facts
		.map(
			(fact) =>
				`${fact.language_name} from ${fact.provider} (${fact.subject}), ${fact.sync_label}, ${membersText(fact.members)}`,
		)
		.join(". ");
}

// The reputation entries of a release that are rated, uploader first.
function reputationEntries(
	reputation?: MeshReleaseReputation | null,
): MeshReputationEntry[] {
	if (!reputation) return [];
	return [reputation.uploader, reputation.group].filter(
		(entry): entry is MeshReputationEntry => !!entry,
	);
}

function membersText(count: number): string {
	return count === 1 ? "1 member" : `${count} members`;
}

// The tooltip for the speed hint, with the average speed, time and member count.
function meshSpeedTitle(hint: MeshSpeedHint): string {
	return `Downloaded by ${membersText(hint.members)} at ${formatSpeed(hint.speed)} on average, in ${formatDuration(hint.seconds)}. Used only to break ties between releases the profile scores the same.`;
}

// The tooltip for a release known only from mesh members.
function meshOriginTitle(origin: MeshReleaseOrigin): string {
	const who = origin.member ? `member ${origin.member}` : "a member";
	const where = origin.mesh ? ` of ${origin.mesh}` : "";
	const others =
		origin.members > 1 ? ` ${origin.members} members listed it.` : "";
	return `Known only from ${who}${where}.${others} Kinora has not indexed it from a source of its own, so it counts as the lowest trust tier and the site name is not verified.`;
}

const MESH_MALWARE_REASONS: Record<string, string> = {
	executable: "executable files",
	fake: "a fake release",
};

// The warning text for a mesh malware report, with the reporter count and reasons.
function meshMalwareText(report: MeshMalwareReport): string {
	const members =
		report.reporters === 1
			? "1 mesh member"
			: report.reporters > 1
				? `${report.reporters} mesh members`
				: "";
	const strangers = report.global_reporters
		? `${report.global_reporters} global mesh node${report.global_reporters === 1 ? "" : "s"}`
		: "";
	const who =
		[members, strangers].filter(Boolean).join(" and ") || "mesh members";
	const reasons = report.reasons
		.map((reason) => MESH_MALWARE_REASONS[reason] || reason)
		.join(" and ");
	const check = MESH_CHECK_SUFFIX[report.verification] ?? "";
	return `Reported as malware by ${who}${reasons ? `, for ${reasons}` : ""}${check}`;
}

// What Kinora's own check of the file list found, appended to the warning.
const MESH_CHECK_SUFFIX: Record<string, string> = {
	confirmed: ". Confirmed by Kinora's check",
	unconfirmed: ". Kinora's check found no forbidden files",
	pending: ". Kinora's check is pending",
};

// The longer explanation of the check state for the download confirmation.
function meshCheckDetail(report: MeshMalwareReport): string {
	if (report.verification === "confirmed") {
		return "Kinora's own check of the file list found files it always forbids, so automatic downloads skip this torrent.";
	}
	if (report.verification === "unconfirmed") {
		const contradicted =
			report.contradicted > 0
				? ` The check contradicts the report of ${report.contradicted === 1 ? "1 member" : `${report.contradicted} members`}.`
				: "";
		return `Kinora's own check of the file list found no forbidden files, so this is only a warning.${contradicted}`;
	}
	return "Kinora has not checked the file list yet. Automatic downloads prefer other releases until it does.";
}

interface IndexerStatus {
	name: string;
	status: "success" | "error";
	count?: number;
	error?: string;
	// Answered from the index because a mesh member searched this site for the same query lately.
	mesh_cache?: boolean;
}

interface SearchResponse {
	results: TorrentResult[];
	indexers?: IndexerStatus[];
}

interface SearchOptions {
	all_options: {
		resolutions: string[];
		sources: string[];
		codecs: string[];
		audio_codecs: string[];
		audio_channels: string[];
		hdr: string[];
	};
	available_indexers: string[];
	profile: {
		id: number | null;
		name: string | null;
		resolutions: string[];
		indexers: string[];
	} | null;
}

interface InteractiveSearchModalProps {
	isOpen: boolean;
	onClose: () => void;
	mediaType: "movie" | "show" | "anime" | "album" | "track";
	// Null when the item is not in the library yet (deferred add). ensureMediaId creates
	// it on the first download and returns its id.
	mediaId: number | null;
	mediaTitle: string;
	// TMDB poster path or cover URL shown on toasts about this item.
	mediaPoster?: string | null;
	searchQuery?: string;
	episodeId?: number;
	episodeInfo?: string;
	// Creates the library item on demand (first download) and returns its id, or null on
	// failure. When absent, mediaId must already be set.
	ensureMediaId?: () => Promise<number | null>;
	// Profile to score/validate against while no item exists yet (deferred add).
	profileId?: number | null;
	// Provided in the deferred-add flow to let the user pick the profile from the search.
	// Updating it changes which profile the item is created with on download.
	onProfileChange?: (id: number | null) => void;
}

type SortField = "seeders" | "size" | "upload_date" | "quality";
type SortDirection = "asc" | "desc";

// True when the text is a magnet link or a direct .torrent URL rather than a search term.
const isMagnetOrTorrentUrl = (input: string): boolean => {
	const t = input.trim().toLowerCase();
	return (
		t.startsWith("magnet:?") || /^https?:\/\/\S+\.torrent(\?\S*)?$/.test(t)
	);
};

// Turn a pasted magnet/.torrent URL into a single downloadable result. The title comes from
// the magnet display name, and the quality is filled in once the backend parses that title.
// Size and seeders are unknown until it downloads.
const buildManualRelease = (input: string): TorrentResult => {
	const trimmed = input.trim();
	const isMagnet = trimmed.toLowerCase().startsWith("magnet:");
	let title = "Manual link";
	let infoHash = "";
	if (isMagnet) {
		const params = new URLSearchParams(
			trimmed.slice(trimmed.indexOf("?") + 1),
		);
		const xt = params.get("xt") || "";
		const hashMatch = xt.match(/urn:btih:([a-z0-9]+)/i);
		if (hashMatch) infoHash = hashMatch[1];
		const dn = params.get("dn");
		title = dn || infoHash || "Magnet link";
	} else {
		try {
			title = decodeURIComponent(
				trimmed.split("/").pop() || "Torrent file",
			);
		} catch {
			title = "Torrent file";
		}
	}
	return {
		title,
		size: 0,
		seeders: 0,
		leechers: 0,
		quality: "Unknown",
		source: "",
		indexer: "Manual",
		indexer_page_url: "",
		torrent_url: isMagnet ? "" : trimmed,
		magnet_link: isMagnet ? trimmed : "",
		info_hash: infoHash,
		upload_date: "",
		uploader: "",
	};
};

export default function InteractiveSearchModal({
	isOpen,
	onClose,
	mediaType,
	mediaId,
	mediaTitle,
	mediaPoster,
	searchQuery: initialSearchQuery,
	episodeId,
	episodeInfo,
	ensureMediaId,
	profileId,
	onProfileChange,
}: InteractiveSearchModalProps) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const { canDownload, hasPermission } = usePermissions();
	// Adding an uploader to the Trusted uploaders list needs the settings permission.
	const canManageTrusted = hasPermission("system.settings");
	const addTrustedMutation = useAddTrustedUploader();
	// Downloading a release needs the download permission for its media type.
	const canDownloadHere = canDownload(mediaType);
	const toastMedia = { poster: mediaPoster, name: mediaTitle };
	// Resolved library-item id. Starts from the prop and is filled in by ensureMediaId on
	// the first download when the item is added lazily.
	const [effectiveMediaId, setEffectiveMediaId] = useState<number | null>(
		mediaId,
	);
	const [searchQuery, setSearchQuery] = useState(
		initialSearchQuery || mediaTitle,
	);
	const [sortField, setSortField] = useState<SortField>("seeders");
	const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
	const [qualityFilter, setQualityFilter] = useState<string>("all");
	const [indexerFilter, setIndexerFilter] = useState<string>("all");
	const [showFilters, setShowFilters] = useState(false);
	const [indexerStatus, setIndexerStatus] = useState<IndexerStatus[]>([]);
	const [selectedIndexers, setSelectedIndexers] = useState<string[]>([]);
	const [selectedQuality, setSelectedQuality] = useState<string>("all");
	const [showValidation, setShowValidation] = useState(false);
	// A pasted magnet / .torrent URL shown as a single downloadable result instead of running
	// an indexer search. Cleared when a normal text search runs or the modal reopens.
	const [manualRelease, setManualRelease] = useState<TorrentResult | null>(
		null,
	);
	// Monitoring decision applied by the last manual download (movie/show/anime). Backed by a
	// one-click override that flips the item between satisfied and keep-monitoring.
	const [downloadMonitoringMode, setDownloadMonitoringMode] = useState<
		"satisfied" | "monitoring" | null
	>(null);
	// Release awaiting the pre-download satisfied/keep-monitoring confirmation, plus the chosen mode.
	const [pendingDownload, setPendingDownload] =
		useState<TorrentResult | null>(null);
	const [pendingChoice, setPendingChoice] = useState<
		"satisfied" | "monitoring"
	>("monitoring");
	// Set once the user ticks the box to download a release the template does not allow.
	const [outsideTemplateConfirmed, setOutsideTemplateConfirmed] =
		useState(false);
	// Set once the user ticks the box to download a torrent mesh members reported as malware.
	const [meshWarningConfirmed, setMeshWarningConfirmed] = useState(false);
	// Full site lists read from ext.to detail pages, keyed by detail page URL. A search
	// result names only the first site, so these replace the result's trust details.
	const [siteChecks, setSiteChecks] = useState<
		Record<string, Partial<TorrentResult>>
	>({});
	// Detail page URL of the release whose sites are being read, if any.
	const [checkingSitesFor, setCheckingSitesFor] = useState<string | null>(
		null,
	);
	// Instant results from the local release index, shown while the live indexer
	// sweep is still running. Replaced by the live response when it lands.
	const [localResults, setLocalResults] = useState<TorrentResult[] | null>(
		null,
	);
	// Monotonic id per local-pass request, so a slow stale response can never
	// overwrite the results of a newer search.
	const localSearchSeq = useRef(0);

	// Preview the validation rules that will apply to a download from this media's profile.
	// Tracks are validated under their album/music profile rules.
	const previewMediaType = mediaType === "track" ? "album" : mediaType;
	const { data: validationPreview } = useQuery({
		queryKey: [
			"validation-preview",
			previewMediaType,
			effectiveMediaId,
			profileId,
		],
		queryFn: () =>
			getValidationPreview(
				effectiveMediaId != null
					? {
							media_type: previewMediaType,
							media_id: effectiveMediaId,
						}
					: {
							media_type: previewMediaType,
							profile_id: profileId ?? undefined,
						},
			),
		// With no item and no profile there is nothing to validate against.
		enabled: isOpen && (effectiveMediaId != null || profileId != null),
	});

	// Fetch available options from backend. Before an item exists (deferred add) pass the
	// chosen profile so its indexers/resolutions still apply; media_id 0 is a no-op lookup.
	const { data: searchOptions } = useQuery({
		queryKey: ["search-options", mediaType, effectiveMediaId, profileId],
		queryFn: async () => {
			const response = await api.get(
				`/search/options/${mediaType}/${effectiveMediaId ?? 0}`,
				{
					params:
						effectiveMediaId == null && profileId != null
							? { profile_id: profileId }
							: undefined,
				},
			);
			return response.data as SearchOptions;
		},
		enabled: isOpen,
	});

	// Position of a resolution in the backend's best-first list. Unknown values sort last.
	const resolutionRank = (quality: string): number => {
		const rank = (searchOptions?.all_options?.resolutions ?? []).indexOf(
			quality,
		);
		return rank === -1 ? Number.MAX_SAFE_INTEGER : rank;
	};

	// In the deferred-add flow the item does not exist yet, so let the user pick the media
	// profile right here. It drives validation/indexers and the profile the item is created
	// with on download. For an existing library item the profile is fixed, so no picker.
	const showProfilePicker = effectiveMediaId == null && !!onProfileChange;
	const { data: profileList } = useQuery({
		queryKey: ["media-profiles"],
		queryFn: async () => {
			const response = await api.get("/media-profiles");
			return response.data as { id: number; name: string }[];
		},
		enabled: isOpen && showProfilePicker,
	});

	// Seed the selected indexers from the profile, falling back to everything
	// available. Runs when the options arrive rather than in an effect.
	const [seededOptions, setSeededOptions] = useState(searchOptions);
	if (searchOptions !== seededOptions) {
		setSeededOptions(searchOptions);
		if (searchOptions) {
			const profileIndexers = searchOptions.profile?.indexers || [];
			const availableIndexers = searchOptions.available_indexers || [];
			if (profileIndexers.length > 0) {
				setSelectedIndexers(
					profileIndexers.filter((i) =>
						availableIndexers.includes(i),
					),
				);
			} else {
				setSelectedIndexers(availableIndexers);
			}
		}
	}

	// The modal stays mounted while closed, so opening it clears the previous
	// session and starts from the query the parent passed, which can carry an artist
	// or a year the title alone lacks.
	const openKey = `${isOpen}|${mediaTitle}|${mediaId}|${initialSearchQuery ?? ""}`;
	const [prevOpenKey, setPrevOpenKey] = useState(openKey);
	if (openKey !== prevOpenKey) {
		setPrevOpenKey(openKey);
		if (isOpen) {
			setSearchQuery(initialSearchQuery || mediaTitle);
			setDownloadMonitoringMode(null);
			setEffectiveMediaId(mediaId);
			setManualRelease(null);
			setPendingDownload(null);
			setLocalResults(null);
		}
	}

	// Refs cannot be touched during render, so the in-flight local pass from a
	// previous open is invalidated here instead.
	useEffect(() => {
		if (isOpen) {
			localSearchSeq.current++;
		}
	}, [openKey, isOpen]);

	// Keep the resolved id in sync if the parent supplies one after mount.
	const [prevMediaId, setPrevMediaId] = useState(mediaId);
	if (mediaId !== prevMediaId) {
		setPrevMediaId(mediaId);
		if (mediaId != null) {
			setEffectiveMediaId(mediaId);
		}
	}

	const backdropProps = useModalDismiss({ onClose, isOpen });

	// The typed search and its filters, the leading part of the interactive search key.
	const searchTermsKey = [
		"interactive-search",
		mediaType,
		searchQuery,
		selectedIndexers,
		selectedQuality,
	];

	const {
		data: searchResults,
		isLoading,
		refetch,
		isFetching,
	} = useQuery({
		// Every value the request sends is part of the key, since the backend scores
		// results against the item, episode and profile.
		queryKey: [...searchTermsKey, effectiveMediaId, episodeId, profileId],
		// A deferred add fills in effectiveMediaId on the first download. The results on
		// screen stay listed while only the item, episode or profile part of the key moved.
		placeholderData: (previous, previousQuery) =>
			previousQuery &&
			JSON.stringify(
				previousQuery.queryKey.slice(0, searchTermsKey.length),
			) === JSON.stringify(searchTermsKey)
				? previous
				: undefined,
		queryFn: async () => {
			const response = await api.post("/search/interactive", {
				query: searchQuery,
				media_type: mediaType,
				media_id: effectiveMediaId,
				episode_id: episodeId,
				indexers: selectedIndexers.length > 0 ? selectedIndexers : null,
				quality: selectedQuality !== "all" ? selectedQuality : null,
				profile_id: profileId ?? null,
			});
			const data = response.data as SearchResponse;
			if (data.indexers) {
				setIndexerStatus(data.indexers);
			}
			return data.results;
		},
		enabled: false,
	});

	const downloadMutation = useMutation({
		mutationFn: async ({
			result,
			keepMonitoring,
		}: {
			result: TorrentResult;
			keepMonitoring?: boolean;
		}) => {
			// Resolve the target item, creating it now if the add was deferred until download.
			let targetId = effectiveMediaId;
			if (targetId == null && ensureMediaId) {
				targetId = await ensureMediaId();
				if (targetId != null) {
					setEffectiveMediaId(targetId);
				}
			}
			if (targetId == null) {
				throw new Error("Could not add this item to your library");
			}
			const response = await api.post("/search/download-release", {
				torrent_url: result.torrent_url,
				magnet_link: result.magnet_link,
				media_type: mediaType,
				media_id: targetId,
				episode_id: episodeId,
				indexer: result.indexer,
				indexer_page_url: result.indexer_page_url,
				title: result.title,
				quality: result.quality,
				size: result.size,
				seeders: result.seeders,
				// Chosen before the download: TRUE keeps monitoring for upgrades, FALSE marks the item
				// satisfied. Undefined lets the backend decide from the profile score.
				keep_monitoring: keepMonitoring,
				uploader: result.uploader || null,
				trust_category: result.trust_category ?? null,
				origin_sites: result.origin_sites ?? [],
				confirmed_outside_template:
					result.allowed_by_template === false,
				info_hash: result.info_hash || null,
				// Only sent after the user ticked the confirmation in the download dialog.
				confirmed_mesh_warning: !!result.mesh_malware,
			});
			return { ...response.data, targetId };
		},
		onSuccess: (data) => {
			if (data?.monitoring_mode === "satisfied") {
				setDownloadMonitoringMode("satisfied");
				toast.success("Download started", {
					media: toastMedia,
					description: "Marked satisfied. Upgrade search is off",
					actions: [
						{
							label: "Keep monitoring",
							onClick: () => {
								overrideMonitoringMutation.mutate("monitoring");
							},
						},
					],
				});
			} else if (data?.monitoring_mode === "monitoring") {
				setDownloadMonitoringMode("monitoring");
				toast.success("Download started", {
					media: toastMedia,
					description: "Keeping it monitored for upgrades",
					actions: [
						{
							label: "Mark satisfied",
							onClick: () => {
								overrideMonitoringMutation.mutate("satisfied");
							},
						},
					],
				});
			} else {
				toast.success("Download started", { media: toastMedia });
			}
			queryClient.invalidateQueries({ queryKey: ["history"] });
			// The item's status badge reads from its detail and library list queries.
			invalidateMediaItem(queryClient, mediaType, data.targetId);
		},
		onError: (error: any, variables) => {
			// A pasted magnet has no search flags, so a mesh malware refusal opens the
			// confirmation for it instead of failing.
			if (isMeshMalwareRefusal(error) && !variables.result.mesh_malware) {
				setPendingChoice("monitoring");
				setOutsideTemplateConfirmed(false);
				setMeshWarningConfirmed(false);
				setPendingDownload({
					...variables.result,
					mesh_malware: {
						reporters: 0,
						reasons: [],
						verification: "pending",
						contradicted: 0,
					},
				});
				return;
			}
			// Axios errors carry response.data.detail. Guard failures (permission or approval)
			// throw a plain Error whose message explains why the item could not be added.
			toast.error("Couldn't start download", {
				media: toastMedia,
				description: apiErrorMessage(error, error.message),
				actions: [
					{
						label: "Retry",
						onClick: () => {
							downloadMutation.mutate(variables);
						},
					},
				],
			});
		},
	});

	// Endpoint that owns this item's monitoring/upgrade flag. Mirrors MonitoringOptionsDropdown:
	// music types live under /music, anime is singular, movies/shows are plural.
	const monitoringEndpoint = () => {
		if (mediaType === "album" || mediaType === "track") {
			return `/music/${mediaType}s/${effectiveMediaId}/monitoring`;
		}
		if (mediaType === "anime") {
			return `/anime/${effectiveMediaId}/monitoring`;
		}
		return `/${mediaType}s/${effectiveMediaId}/monitoring`;
	};

	// One-click override of the post-download monitoring decision. satisfied => upgrade_allowed
	// FALSE (stop searching); monitoring => TRUE (keep searching for upgrades).
	const overrideMonitoringMutation = useMutation({
		mutationFn: async (nextMode: "satisfied" | "monitoring") => {
			await api.put(monitoringEndpoint(), {
				upgradeAllowed: nextMode === "monitoring",
			});
			return nextMode;
		},
		onSuccess: (nextMode) => {
			setDownloadMonitoringMode(nextMode);
			if (effectiveMediaId != null) {
				invalidateMediaItem(queryClient, mediaType, effectiveMediaId);
			}
			if (nextMode === "monitoring") {
				toast.success("Keeping monitored for upgrades", {
					media: toastMedia,
				});
			} else {
				toast.success("Marked satisfied", {
					media: toastMedia,
					description: "Upgrade search is off",
				});
			}
		},
		onError: (error: any, nextMode) => {
			toast.error("Couldn't update monitoring", {
				media: toastMedia,
				description: apiErrorMessage(error, error.message),
				actions: [
					{
						label: "Retry",
						onClick: () => {
							overrideMonitoringMutation.mutate(nextMode);
						},
					},
				],
			});
		},
	});

	const handleSearch = () => {
		const trimmed = searchQuery.trim();
		if (!trimmed) return;
		// A pasted magnet / .torrent URL is downloaded directly rather than searched for.
		if (isMagnetOrTorrentUrl(trimmed)) {
			const release = buildManualRelease(trimmed);
			setManualRelease(release);
			// The release parser reads the quality. A reply for a link replaced in the
			// meantime is dropped.
			api.get("/media-profiles/parse-title", {
				params: { title: release.title },
			})
				.then((response) => {
					const quality = response.data?.quality || "Unknown";
					setManualRelease((current) =>
						current && current.title === release.title
							? { ...current, quality }
							: current,
					);
				})
				.catch(() => {});
			return;
		}
		setManualRelease(null);
		setLocalResults(null);
		// Local-index pass renders instantly while the live sweep runs. The
		// sequence check drops responses from superseded searches.
		const seq = ++localSearchSeq.current;
		api.post("/search/interactive", {
			query: trimmed,
			media_type: mediaType,
			media_id: effectiveMediaId,
			episode_id: episodeId,
			indexers: selectedIndexers.length > 0 ? selectedIndexers : null,
			quality: selectedQuality !== "all" ? selectedQuality : null,
			local_only: true,
			profile_id: profileId ?? null,
		})
			.then((response) => {
				if (seq !== localSearchSeq.current) return;
				const data = response.data as SearchResponse;
				setLocalResults(data.results ?? []);
			})
			.catch(() => {
				// The live sweep is the source of truth; a failed local pass just
				// means no instant results.
			});
		refetch();
	};

	const handleKeyPress = (e: React.KeyboardEvent) => {
		if (e.key === "Enter") {
			handleSearch();
		}
	};

	const sortResults = (results: TorrentResult[]): TorrentResult[] => {
		return [...results].sort((a, b) => {
			// Torrents mesh members reported dead go below every alternative in any sort order.
			if (!!a.mesh_dead !== !!b.mesh_dead) return a.mesh_dead ? 1 : -1;
			let comparison = 0;
			switch (sortField) {
				case "seeders":
					comparison = a.seeders - b.seeders;
					break;
				case "size":
					comparison = a.size - b.size;
					break;
				case "upload_date":
					comparison =
						new Date(a.upload_date).getTime() -
						new Date(b.upload_date).getTime();
					break;
				case "quality":
					comparison =
						resolutionRank(a.quality) - resolutionRank(b.quality);
					break;
			}
			return sortDirection === "desc" ? -comparison : comparison;
		});
	};

	const filterResults = (results: TorrentResult[]): TorrentResult[] => {
		return results.filter((r) => {
			if (qualityFilter !== "all" && r.quality !== qualityFilter)
				return false;
			if (indexerFilter !== "all" && r.indexer !== indexerFilter)
				return false;
			return true;
		});
	};

	// Live results win once they arrive; until then the local-index pass fills the list.
	const activeResults = searchResults ?? localResults;
	const showingLocalWhileLive =
		!searchResults && !!localResults && isFetching;
	const processedResults = activeResults
		? sortResults(
				filterResults(
					activeResults.map((r) =>
						siteChecks[r.indexer_page_url]
							? { ...r, ...siteChecks[r.indexer_page_url] }
							: r,
					),
				),
			)
		: [];
	// A pasted magnet / .torrent URL shows as the only result; otherwise show indexer results.
	const displayResults = manualRelease ? [manualRelease] : processedResults;
	// The satisfied/keep-monitoring choice is only honored by the backend for these types, so
	// only they get the pre-download confirmation; others download directly.
	const monitoringApplies = ["movie", "show", "anime", "album"].includes(
		mediaType,
	);

	// Read every site an ext.to release is listed on. When the full list puts it inside
	// the template, the row and the open confirmation update and no override is needed.
	const checkReleaseSites = async (result: TorrentResult) => {
		const pageUrl = result.indexer_page_url;
		setCheckingSitesFor(pageUrl);
		await withCleanup(
			async () => {
				try {
					const response = await api.post("/search/check-sites", {
						indexer: result.indexer,
						indexer_page_url: pageUrl,
						title: result.title,
						uploader: result.uploader || null,
						uploader_badge: result.uploader_badge ?? null,
						origin_sites: result.origin_sites ?? [],
						profile_id: profileId ?? null,
						media_type: mediaType,
						media_id: effectiveMediaId,
					});
					const update = response.data as Partial<TorrentResult>;
					setSiteChecks((prev) => ({ ...prev, [pageUrl]: update }));
					setPendingDownload((prev) =>
						prev && prev.indexer_page_url === pageUrl
							? { ...prev, ...update }
							: prev,
					);
				} catch {
					// The release keeps its search result details and the override stays available.
				}
			},
			() => {
				setCheckingSitesFor((current) =>
					current === pageUrl ? null : current,
				);
			},
		);
	};

	// Start a download: confirm the satisfied/keep-monitoring choice first where it applies.
	const startDownload = (result: TorrentResult) => {
		if (
			monitoringApplies ||
			result.allowed_by_template === false ||
			result.mesh_malware
		) {
			setPendingChoice("monitoring");
			setOutsideTemplateConfirmed(false);
			setMeshWarningConfirmed(false);
			setPendingDownload(result);
			if (
				result.allowed_by_template === false &&
				result.indexer === "ext.to" &&
				result.indexer_page_url &&
				!siteChecks[result.indexer_page_url]
			) {
				void checkReleaseSites(result);
			}
		} else {
			downloadMutation.mutate({ result });
		}
	};

	// Get quality options from backend (resolutions)
	const qualityOptions = searchOptions?.all_options?.resolutions ?? [];
	// Get available indexers from backend
	const availableIndexers = searchOptions?.available_indexers ?? [];

	// Toggle indexer selection
	const toggleIndexer = (indexer: string) => {
		setSelectedIndexers((prev) =>
			prev.includes(indexer)
				? prev.filter((i) => i !== indexer)
				: [...prev, indexer],
		);
	};

	const pendingDownloadBackdropProps = useModalDismiss({
		onClose: () => setPendingDownload(null),
		isOpen: isOpen && pendingDownload !== null,
		closeOnOutsideClick: true,
		disabled: downloadMutation.isPending,
	});

	if (!isOpen) return null;

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/50 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div className="bg-background rounded-lg w-full max-w-5xl max-h-[90vh] border border-border shadow-2xl flex flex-col">
				<div className="flex items-center justify-between p-4 border-b border-border">
					<div>
						<h2 className="text-xl font-bold">
							Interactive Search
						</h2>
						<p className="text-sm text-muted-foreground">
							{mediaTitle}
							{episodeInfo && (
								<span className="ml-2">{episodeInfo}</span>
							)}
						</p>
					</div>
					<button
						onClick={onClose}
						className="p-2 hover:bg-muted rounded-lg transition cursor-pointer"
					>
						<X className="w-5 h-5" />
					</button>
				</div>

				<div className="p-4 border-b border-border space-y-3">
					{showProfilePicker && (
						<div className="flex items-center gap-2">
							<label className="text-sm text-muted-foreground whitespace-nowrap">
								Media profile:
							</label>
							<SelectDropdown<number | string>
								value={profileId ?? ""}
								options={[
									{ value: "", label: "No profile" },
									...(profileList ?? []).map((p) => ({
										value: p.id,
										label: p.name,
									})),
								]}
								onChange={(v) =>
									onProfileChange?.(
										v !== "" ? Number(v) : null,
									)
								}
								ariaLabel="Media profile"
								className="w-48 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
							/>
						</div>
					)}
					<div className="flex gap-2">
						<div className="flex-1 relative">
							<Search className="absolute left-3 top-1/2 transform -translate-y-1/2 w-5 h-5 text-muted-foreground" />
							<input
								type="text"
								value={searchQuery}
								onChange={(e) => setSearchQuery(e.target.value)}
								onKeyPress={handleKeyPress}
								placeholder="Search for releases, or paste a magnet / .torrent URL"
								className="w-full pl-10 pr-4 py-2 bg-muted border border-border rounded-lg focus:outline-none focus:ring-2 focus:ring-primary"
							/>
						</div>
						<button
							onClick={handleSearch}
							disabled={isLoading || isFetching}
							className="px-6 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2"
						>
							{isLoading || isFetching ? (
								<Loader2 className="w-5 h-5 animate-spin" />
							) : isMagnetOrTorrentUrl(searchQuery) ? (
								<Download className="w-5 h-5" />
							) : (
								<Search className="w-5 h-5" />
							)}
							{isMagnetOrTorrentUrl(searchQuery)
								? "Load link"
								: "Search"}
						</button>
						<button
							onClick={() => setShowFilters(!showFilters)}
							className={`px-4 py-2 rounded-lg transition cursor-pointer flex items-center gap-2 ${
								showFilters
									? "bg-primary text-primary-foreground"
									: "bg-muted hover:bg-muted/80"
							}`}
						>
							<Filter className="w-5 h-5" />
							<ChevronDown
								className={`w-4 h-4 transition ${showFilters ? "rotate-180" : ""}`}
							/>
						</button>
						<button
							onClick={() => setShowValidation(!showValidation)}
							title="Validation rules preview"
							className={`px-4 py-2 rounded-lg transition cursor-pointer flex items-center gap-2 ${
								showValidation
									? "bg-primary text-primary-foreground"
									: "bg-muted hover:bg-muted/80"
							}`}
						>
							<ShieldCheck className="w-5 h-5" />
							<ChevronDown
								className={`w-4 h-4 transition ${showValidation ? "rotate-180" : ""}`}
							/>
						</button>
					</div>

					{showValidation && (
						<div className="rounded-lg border border-border bg-muted/40 p-3 text-sm space-y-2">
							{!validationPreview ? (
								<p className="text-xs text-muted-foreground">
									{effectiveMediaId != null ||
									profileId != null
										? "Loading validation rules..."
										: "Select a media profile above to preview its validation rules."}
								</p>
							) : validationPreview.validation_enabled ? (
								<>
									<div className="flex flex-wrap items-center gap-3 text-xs">
										<span className="flex items-center gap-1 text-green-500">
											<ShieldCheck className="w-3.5 h-3.5" />{" "}
											Validation on
										</span>
										<span className="text-muted-foreground">
											On failure:{" "}
											<span className="text-foreground">
												{validationPreview.failure_action.replace(
													"_",
													" & ",
												)}
											</span>
										</span>
									</div>
									<div>
										<p className="text-xs font-medium text-muted-foreground mb-1">
											Allowed file types
										</p>
										<div className="flex flex-wrap gap-1">
											{validationPreview.allowed_extensions.map(
												(ext) => (
													<span
														key={ext}
														className="px-2 py-0.5 rounded bg-green-500/15 text-green-500 text-xs"
													>
														{ext}
													</span>
												),
											)}
										</div>
									</div>
									<div>
										<p className="text-xs font-medium text-muted-foreground mb-1">
											Blocked file types
										</p>
										<div className="flex flex-wrap gap-1">
											{validationPreview.forbidden_extensions.map(
												(ext) => (
													<span
														key={ext}
														className="px-2 py-0.5 rounded bg-destructive/15 text-destructive text-xs"
													>
														{ext}
													</span>
												),
											)}
										</div>
									</div>
									<p className="text-xs text-muted-foreground">
										After downloading, the torrent is paused
										until its files are checked against
										these rules.
									</p>
								</>
							) : (
								<p className="text-xs text-muted-foreground">
									Validation is disabled for this profile.
									Downloads start immediately without a
									file-type check.
								</p>
							)}
						</div>
					)}

					{showFilters && (
						<div className="space-y-3 pt-2">
							{/* Search filters - these affect what is searched */}
							<div className="flex flex-wrap gap-4">
								<div className="flex items-center gap-2">
									<label className="text-sm text-muted-foreground">
										Quality:
									</label>
									<SelectDropdown
										value={selectedQuality}
										options={[
											{ value: "all", label: "All" },
											...qualityOptions.map((q) => ({
												value: q,
												label: q,
											})),
										]}
										onChange={setSelectedQuality}
										ariaLabel="Quality"
										className="w-28 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
									/>
								</div>
								<div className="flex items-center gap-2">
									<label className="text-sm text-muted-foreground">
										Indexers:
									</label>
									<div className="flex flex-wrap gap-1">
										{availableIndexers.map((indexer) => (
											<button
												key={indexer}
												onClick={() =>
													toggleIndexer(indexer)
												}
												className={`px-2 py-1 text-xs rounded transition cursor-pointer ${
													selectedIndexers.includes(
														indexer,
													)
														? "bg-primary text-primary-foreground"
														: "bg-muted hover:bg-muted/80 text-muted-foreground"
												}`}
											>
												{indexer}
											</button>
										))}
									</div>
								</div>
							</div>
							{/* Result sorting and filtering */}
							<div className="flex flex-wrap gap-4">
								<div className="flex items-center gap-2">
									<label className="text-sm text-muted-foreground">
										Filter results:
									</label>
									<SelectDropdown
										value={qualityFilter}
										options={[
											{
												value: "all",
												label: "All qualities",
											},
											...qualityOptions.map((q) => ({
												value: q,
												label: q,
											})),
										]}
										onChange={setQualityFilter}
										ariaLabel="Filter results by quality"
										className="w-36 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
									/>
									<SelectDropdown
										value={indexerFilter}
										options={[
											{
												value: "all",
												label: "All indexers",
											},
											...availableIndexers.map((i) => ({
												value: i,
												label: i,
											})),
										]}
										onChange={setIndexerFilter}
										ariaLabel="Filter results by indexer"
										className="w-40 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
									/>
								</div>
								<div className="flex items-center gap-2">
									<label className="text-sm text-muted-foreground">
										Sort by:
									</label>
									<SelectDropdown<SortField>
										value={sortField}
										options={[
											{
												value: "seeders",
												label: "Seeders",
											},
											{ value: "size", label: "Size" },
											{
												value: "quality",
												label: "Quality",
											},
											{
												value: "upload_date",
												label: "Date",
											},
										]}
										onChange={setSortField}
										ariaLabel="Sort by"
										className="w-28 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
									/>
									<button
										onClick={() =>
											setSortDirection(
												sortDirection === "asc"
													? "desc"
													: "asc",
											)
										}
										className="p-1.5 bg-muted rounded-lg hover:bg-muted/80 transition cursor-pointer"
									>
										{sortDirection === "desc" ? (
											<SortDesc className="w-4 h-4" />
										) : (
											<SortAsc className="w-4 h-4" />
										)}
									</button>
								</div>
							</div>
						</div>
					)}

					{indexerStatus.length > 0 && (
						<div className="flex flex-wrap gap-2 pt-2">
							{indexerStatus.map((indexer) => (
								<div
									key={indexer.name}
									className={`flex items-center gap-1.5 px-2 py-1 rounded text-xs ${
										indexer.status === "success"
											? "bg-green-500/20 text-green-500"
											: "bg-destructive/20 text-destructive"
									}`}
									title={
										indexer.error ||
										(indexer.mesh_cache
											? `${indexer.count} results from the index. A mesh member searched this site for the same query lately`
											: `${indexer.count} results`)
									}
								>
									<span
										className={`w-1.5 h-1.5 rounded-full ${
											indexer.status === "success"
												? "bg-green-500"
												: "bg-destructive"
										}`}
									/>
									{indexer.name}
									{indexer.mesh_cache && (
										<span className="text-muted-foreground">
											mesh cache
										</span>
									)}
									{indexer.status === "success" &&
										indexer.count !== undefined && (
											<span className="text-muted-foreground">
												({indexer.count})
											</span>
										)}
									{indexer.status === "error" &&
										indexer.error && (
											<span className="text-muted-foreground">
												- {indexer.error}
											</span>
										)}
								</div>
							))}
						</div>
					)}
				</div>

				{downloadMonitoringMode && (
					<div className="mx-4 mt-3 flex items-center justify-between gap-3 rounded-lg border border-border bg-muted/50 px-4 py-2 text-sm">
						<span className="text-muted-foreground">
							{downloadMonitoringMode === "satisfied"
								? "Downloaded release meets this profile. Marked satisfied, upgrade search is off."
								: "Downloaded release is below this profile. Keeping it monitored for upgrades."}
						</span>
						<button
							onClick={() =>
								overrideMonitoringMutation.mutate(
									downloadMonitoringMode === "satisfied"
										? "monitoring"
										: "satisfied",
								)
							}
							disabled={overrideMonitoringMutation.isPending}
							className="shrink-0 rounded-md border border-border px-3 py-1 text-foreground hover:bg-muted disabled:opacity-50 cursor-pointer transition"
						>
							{downloadMonitoringMode === "satisfied"
								? "Keep monitoring for upgrades"
								: "Mark satisfied"}
						</button>
					</div>
				)}

				<div className="flex-1 overflow-y-auto p-4">
					{(isLoading || isFetching) &&
					!manualRelease &&
					!(localResults && localResults.length > 0) ? (
						<div className="flex flex-col items-center justify-center py-16">
							<Loader2 className="w-10 h-10 animate-spin text-primary mb-4" />
							<p className="text-muted-foreground">
								Searching indexers...
							</p>
						</div>
					) : displayResults.length > 0 ? (
						<div className="space-y-2">
							<div className="text-sm text-muted-foreground mb-3">
								{manualRelease ? (
									<span>Pasted link ready to download</span>
								) : (
									<>
										{processedResults.length} results found
										{activeResults &&
											processedResults.length !==
												activeResults.length && (
												<span>
													{" "}
													(
													{activeResults.length -
														processedResults.length}{" "}
													filtered)
												</span>
											)}
										{showingLocalWhileLive && (
											<span className="flex items-center gap-1 text-yellow-500">
												<Loader2 className="w-3.5 h-3.5 animate-spin" />
												From local index, live search
												running...
											</span>
										)}
									</>
								)}
							</div>
							{displayResults.map((result, index) => (
								<div
									key={index}
									className={`bg-muted/50 rounded-lg p-4 border border-border hover:border-primary/50 transition ${
										result.allowed_by_template === false
											? "opacity-60"
											: ""
									}`}
								>
									<div className="flex items-start justify-between gap-4">
										<div className="flex-1 min-w-0">
											{result.indexer_page_url ||
											result.torrent_url ? (
												<a
													href={
														result.indexer_page_url ||
														result.torrent_url
													}
													target="_blank"
													rel="noopener noreferrer"
													onClick={(e) =>
														e.stopPropagation()
													}
													className="block font-medium text-sm truncate mb-2 hover:text-primary hover:underline"
													title={`Open release page: ${result.title}`}
												>
													{result.title}
												</a>
											) : (
												<h4
													className="font-medium text-sm truncate mb-2"
													title={result.title}
												>
													{result.title}
												</h4>
											)}
											<div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
												<span className="flex items-center gap-1">
													<HardDrive className="w-3.5 h-3.5" />
													{formatBytes(result.size)}
												</span>
												<span
													className="flex items-center gap-1 text-green-500"
													title={
														result.tracker_seen_at
															? `From a tracker seeder refresh ${new Date(result.tracker_seen_at).toLocaleString()}`
															: undefined
													}
												>
													<Users className="w-3.5 h-3.5" />
													{result.seeders} seeders
												</span>
												{result.quality && (
													<span className="px-2 py-0.5 bg-primary/20 text-primary rounded">
														{result.quality}
													</span>
												)}
												{result.source && (
													<span className="px-2 py-0.5 bg-muted rounded">
														{result.source}
													</span>
												)}
												<span className="flex items-center gap-1">
													<Clock className="w-3.5 h-3.5" />
													{result.indexer}
												</span>
												{result.uploader && (
													<span
														className={`flex items-center gap-1 ${
															result.trust_category
																? "text-green-500"
																: ""
														}`}
														title={
															result.trust_label ||
															"Unverified"
														}
													>
														{result.trust_category ? (
															<ShieldCheck className="w-3.5 h-3.5" />
														) : (
															<User className="w-3.5 h-3.5" />
														)}
														{result.uploader}
													</span>
												)}
												{!result.uploader &&
													result.trust_category && (
														<span
															className="flex items-center gap-1 text-green-500"
															title={
																result.trust_label
															}
														>
															<ShieldCheck className="w-3.5 h-3.5" />
															{result.trust_label}
														</span>
													)}
												{(
													result.origin_sites || []
												).map((site) => (
													<span
														key={site}
														className="px-2 py-0.5 bg-muted rounded"
														title="Listed on this site"
													>
														{site}
													</span>
												))}
												{result.allowed_by_template ===
													false && (
													<span className="flex items-center gap-1 text-destructive">
														<ShieldAlert className="w-3.5 h-3.5" />
														{result.template_reason ||
															"Not allowed by this profile's template"}
													</span>
												)}
												{result.mesh_malware && (
													<span className="flex items-center gap-1 text-destructive">
														<AlertTriangle className="w-3.5 h-3.5" />
														{meshMalwareText(
															result.mesh_malware,
														)}
													</span>
												)}
												{!!result.mesh_confirm
													?.wrong && (
													<span
														className="flex items-center gap-1 text-destructive"
														title="Members who downloaded it for this title found files of another title"
													>
														<AlertTriangle className="w-3.5 h-3.5" />
														Wrong content reported
														by{" "}
														{membersText(
															result.mesh_confirm
																.wrong,
														)}
													</span>
												)}
												{!!result.mesh_confirm
													?.confirmed && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title="Members imported this release for this title. It only breaks ties between releases the profile scores the same"
													>
														<BadgeCheck className="w-3.5 h-3.5" />
														Confirmed by{" "}
														{membersText(
															result.mesh_confirm
																.confirmed,
														)}
													</span>
												)}
												{!!result.mesh_confirm
													?.failed && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title="Members' validation refused this release for this title"
													>
														<ShieldAlert className="w-3.5 h-3.5" />
														Failed validation for{" "}
														{membersText(
															result.mesh_confirm
																.failed,
														)}
													</span>
												)}
												{result.mesh_speed && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title={meshSpeedTitle(
															result.mesh_speed,
														)}
													>
														<Gauge className="w-3.5 h-3.5" />
														{formatSpeed(
															result.mesh_speed
																.speed,
														)}{" "}
														for members
													</span>
												)}
												{result.mesh_truth
													?.verified && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title={`Measured from the files by ${membersText(result.mesh_truth.members)}. Scored by these values in place of what the title claims, once two members agree. The profile's filters still read the title.`}
													>
														<Microscope className="w-3.5 h-3.5" />
														Mesh verified:{" "}
														{
															result.mesh_truth
																.verified
														}
													</span>
												)}
												{(
													result.mesh_truth
														?.mismatches || []
												).map((mismatch) => (
													<span
														key={mismatch}
														className="flex items-center gap-1 text-destructive"
														title="Members who imported this release measured something other than what its title claims"
													>
														<AlertTriangle className="w-3.5 h-3.5" />
														{mismatch}
													</span>
												))}
												{result.mesh_title_match && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title="Members matched this release name to this title by hand. It only helps a name Kinora's matcher could not match"
													>
														<Link2 className="w-3.5 h-3.5" />
														Matched to this title by{" "}
														{membersText(
															result
																.mesh_title_match
																.members,
														)}
													</span>
												)}
												{!!result.mesh_subtitles
													?.length && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title={meshSubtitlesTitle(
															result.mesh_subtitles,
														)}
													>
														<Captions className="w-3.5 h-3.5" />
														Subtitles members
														matched:{" "}
														{Array.from(
															new Set(
																result.mesh_subtitles.map(
																	(fact) =>
																		fact.language_name,
																),
															),
														).join(", ")}
													</span>
												)}
												{reputationEntries(
													result.mesh_reputation,
												).map((entry) => (
													<span
														key={`${entry.kind}-${entry.name}`}
														className={`flex items-center gap-1 ${
															entry.level ===
															"bad"
																? "text-destructive"
																: "px-2 py-0.5 bg-muted rounded"
														}`}
														title={reputationText(
															entry,
														)}
													>
														{entry.level ===
														"good" ? (
															<ShieldCheck className="w-3.5 h-3.5" />
														) : (
															<AlertTriangle className="w-3.5 h-3.5" />
														)}
														{entry.kind ===
														"uploader"
															? "Uploader"
															: "Group"}{" "}
														{entry.name} has a{" "}
														{entry.level} mesh
														reputation
														{entry.can_add &&
															canManageTrusted && (
																<button
																	type="button"
																	onClick={() =>
																		addTrustedMutation.mutate(
																			entry,
																		)
																	}
																	disabled={
																		addTrustedMutation.isPending
																	}
																	className="flex items-center gap-1 ml-1 px-2 py-0.5 text-xs rounded bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
																	title="Add this uploader to Trusted uploaders. Nothing is added without this click"
																>
																	<UserPlus className="w-3 h-3" />
																	Add to
																	Trusted
																	uploaders
																</button>
															)}
													</span>
												))}
												{result.mesh_dead && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title="Mesh members found no seeders on its trackers, and none were seen since"
													>
														<CircleSlash className="w-3.5 h-3.5" />
														Reported dead
													</span>
												)}
												{result.mesh_origin && (
													<span
														className="flex items-center gap-1 px-2 py-0.5 bg-muted rounded"
														title={meshOriginTitle(
															result.mesh_origin,
														)}
													>
														<Network className="w-3.5 h-3.5" />
														From mesh
														{result.mesh_origin.site
															? `, site ${result.mesh_origin.site}`
															: ""}
													</span>
												)}
												{result.from_cache && (
													<span
														className="px-2 py-0.5 bg-yellow-500/10 text-yellow-500 rounded"
														title={
															result.last_seen_at
																? `Last seen ${new Date(result.last_seen_at).toLocaleString()}`
																: "From local index"
														}
													>
														indexed
													</span>
												)}
											</div>
										</div>
										<div className="flex items-center gap-2">
											<button
												onClick={() =>
													startDownload(result)
												}
												disabled={
													downloadMutation.isPending ||
													!canDownloadHere
												}
												className="p-2 bg-green-600 text-white rounded-lg hover:opacity-90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
												title={
													canDownloadHere
														? "Download"
														: "Downloading needs the download permission for this media type"
												}
											>
												{downloadMutation.isPending ? (
													<Loader2 className="w-4 h-4 animate-spin" />
												) : (
													<Download className="w-4 h-4" />
												)}
											</button>
										</div>
									</div>
								</div>
							))}
						</div>
					) : searchResults ? (
						<div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
							<Search className="w-12 h-12 mb-4 opacity-50" />
							<p>No results found</p>
							<p className="text-sm">
								Try a different search term or adjust filters
							</p>
						</div>
					) : (
						<div className="flex flex-col items-center justify-center py-16 text-muted-foreground">
							<Search className="w-12 h-12 mb-4 opacity-50" />
							<p>Click Search to find releases</p>
						</div>
					)}
				</div>

				<div className="p-4 border-t border-border flex justify-end">
					<button
						onClick={onClose}
						className="px-6 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 transition cursor-pointer"
					>
						Close
					</button>
				</div>
			</div>

			{/* Pre-download confirmation: choose satisfied vs keep-monitoring before downloading. */}
			{pendingDownload && (
				<div
					className="fixed inset-0 z-[80] flex items-center justify-center bg-black/60 p-4"
					{...pendingDownloadBackdropProps}
				>
					<div
						className="w-full max-w-md rounded-lg border border-border bg-card p-5 shadow-xl max-h-[90vh] overflow-y-auto"
						onClick={(e) => e.stopPropagation()}
					>
						<h3 className="text-base font-semibold mb-1">
							Download release
						</h3>
						<p
							className="text-sm text-muted-foreground truncate mb-4"
							title={pendingDownload.title}
						>
							{pendingDownload.title}
						</p>
						{pendingDownload.allowed_by_template === false && (
							<div className="mb-4 rounded-lg border border-destructive/50 bg-destructive/10 p-3 text-sm">
								<p className="flex items-center gap-2 font-medium text-destructive mb-1">
									<ShieldAlert className="w-4 h-4" />
									Outside this profile&apos;s safety template
								</p>
								<p className="text-xs text-muted-foreground mb-2">
									{pendingDownload.template_reason ||
										"The profile's template does not allow this release."}{" "}
									The torrent is still validated before it
									downloads, and your choice is logged.
								</p>
								{checkingSitesFor ===
									pendingDownload.indexer_page_url && (
									<p className="flex items-center gap-2 text-xs text-muted-foreground mb-2">
										<Loader2 className="w-3.5 h-3.5 animate-spin" />
										Checking every site this release is
										listed on
									</p>
								)}
								<label className="flex items-center gap-2 text-xs cursor-pointer">
									<input
										type="checkbox"
										checked={outsideTemplateConfirmed}
										onChange={(e) =>
											setOutsideTemplateConfirmed(
												e.target.checked,
											)
										}
										className="cursor-pointer"
									/>
									Download anyway
								</label>
							</div>
						)}
						{pendingDownload.mesh_malware && (
							<div className="mb-4 rounded-lg border border-destructive/50 bg-destructive/10 p-3 text-sm">
								<p className="flex items-center gap-2 font-medium text-destructive mb-1">
									<AlertTriangle className="w-4 h-4" />
									{meshMalwareText(
										pendingDownload.mesh_malware,
									)}
								</p>
								<p className="text-xs text-muted-foreground mb-2">
									{meshCheckDetail(
										pendingDownload.mesh_malware,
									)}{" "}
									The torrent is still validated before it
									downloads, and your choice is logged.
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
						<div className="space-y-2 mb-5">
							<label className="flex items-start gap-3 rounded-lg border border-border p-3 cursor-pointer hover:bg-muted/50">
								<input
									type="radio"
									name="download-monitoring"
									checked={pendingChoice === "monitoring"}
									onChange={() =>
										setPendingChoice("monitoring")
									}
									className="mt-1 cursor-pointer"
								/>
								<span>
									<span className="block text-sm font-medium">
										Keep monitoring for upgrades
									</span>
									<span className="block text-xs text-muted-foreground">
										Download this now and keep searching for
										a better release later.
									</span>
								</span>
							</label>
							<label className="flex items-start gap-3 rounded-lg border border-border p-3 cursor-pointer hover:bg-muted/50">
								<input
									type="radio"
									name="download-monitoring"
									checked={pendingChoice === "satisfied"}
									onChange={() =>
										setPendingChoice("satisfied")
									}
									className="mt-1 cursor-pointer"
								/>
								<span>
									<span className="block text-sm font-medium">
										Mark satisfied
									</span>
									<span className="block text-xs text-muted-foreground">
										Treat this as fulfilling the profile and
										stop upgrade searches.
									</span>
								</span>
							</label>
						</div>
						<div className="flex justify-end gap-2">
							<button
								onClick={() => setPendingDownload(null)}
								className="px-4 py-2 rounded-lg bg-muted text-foreground hover:opacity-90 transition cursor-pointer"
							>
								Cancel
							</button>
							<button
								onClick={() => {
									const result = pendingDownload;
									const keepMonitoring =
										pendingChoice === "monitoring";
									setPendingDownload(null);
									downloadMutation.mutate({
										result,
										keepMonitoring,
									});
								}}
								disabled={
									downloadMutation.isPending ||
									checkingSitesFor ===
										pendingDownload.indexer_page_url ||
									(pendingDownload.allowed_by_template ===
										false &&
										!outsideTemplateConfirmed) ||
									(!!pendingDownload.mesh_malware &&
										!meshWarningConfirmed)
								}
								className="px-4 py-2 rounded-lg bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer disabled:opacity-50 flex items-center gap-2"
							>
								{downloadMutation.isPending ? (
									<Loader2 className="w-4 h-4 animate-spin" />
								) : (
									<Download className="w-4 h-4" />
								)}
								Download
							</button>
						</div>
					</div>
				</div>
			)}
		</div>
	);
}
