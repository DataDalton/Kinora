"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	ArrowRight,
	CheckCircle,
	ChevronDown,
	ChevronRight,
	Download,
	Loader2,
	Plug,
	Plus,
	RotateCcw,
	Search,
	Trash2,
	XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { countLabel } from "@/lib/format";
import PageHeader from "@/components/PageHeader";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown, { SelectOption } from "@/components/SelectDropdown";
import { useToast } from "@/components/toast/ToastProvider";
import { usePermissions } from "@/contexts/PermissionContext";

type Kind = "movie" | "episode" | "track";
type MatchResult = "matched" | "ambiguous" | "unmatched";

interface JellyfinUser {
	id: string;
	name: string;
	isAdmin: boolean;
	isDisabled: boolean;
}

interface KinoraProfile {
	id: number;
	name: string;
	isKids: boolean;
	accountId: number;
	accountName: string;
}

interface PathMapping {
	kinora_path: string;
	jellyfin_path: string;
}

interface PreviewSample {
	name: string;
	kind: Kind;
	method: string | null;
	match: string | null;
	candidates: string[];
	progress: string;
}

interface UserMappingInfo {
	jellyfinUserId: string;
	jellyfinUserName: string;
	profileId: number;
	profileName: string;
	accountName: string;
}

export interface PreviewUser extends UserMappingInfo {
	counts: Record<Kind, Record<MatchResult, number>>;
	totals: Record<MatchResult, number>;
	methods: Record<string, number>;
	samples: Record<MatchResult, PreviewSample[]>;
}

export interface ReportUser extends UserMappingInfo {
	imported: Record<string, number>;
	unchanged: number;
	removed: number;
	profileMissing: boolean;
	skippedCounts: { ambiguous: number; unmatched: number };
	samples: {
		imported: { name: string; progress: string }[];
		unchanged: { name: string }[];
	};
	skipped: { ambiguous: PreviewSample[]; unmatched: PreviewSample[] };
}

export interface ImportJob {
	id: string;
	status:
		| "previewing"
		| "ready"
		| "importing"
		| "done"
		| "failed"
		| "interrupted";
	stage: string;
	progress: { done: number; total: number };
	serverName: string | null;
	error: string | null;
	preview: { users: PreviewUser[] } | null;
	report: { users: ReportUser[]; finishedAt: number } | null;
}

interface JellyfinSettings {
	url: string;
	path_mappings: PathMapping[];
}

const JOB_QUERY_KEY = ["jellyfin-import-job"];
const RUNNING = new Set(["previewing", "importing"]);
// Profile value of a Jellyfin user left out of the import.
const SKIP_USER = 0;

const KIND_LABELS: Record<Kind, string> = {
	movie: "Movies",
	episode: "Episodes",
	track: "Songs",
};

// Singular name of each imported media type, counted with countLabel.
const IMPORTED_LABELS: Record<string, string> = {
	movie: "movie",
	episode: "episode",
	anime_episode: "anime episode",
	track: "song",
};

const METHOD_LABELS: Record<string, string> = {
	tmdb: "TMDB id",
	tvdb: "TVDB id",
	imdb: "IMDb id",
	path: "file path",
	title: "title and year",
};

const RESULT_LABELS: Record<MatchResult, string> = {
	matched: "Matched",
	ambiguous: "Ambiguous",
	unmatched: "Not found",
};

const inputClass =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";
const cardClass =
	"bg-card text-card-foreground border-border border rounded-lg p-4 shadow-sm space-y-4";
const primaryButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 transition cursor-pointer";
const secondaryButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer";

// Suggests the profile for a Jellyfin user, the one whose profile or account name is the same.
export function suggestProfile(
	user: JellyfinUser,
	profiles: KinoraProfile[],
): number {
	const name = user.name.trim().toLowerCase();
	const byProfile = profiles.find(
		(profile) => profile.name.trim().toLowerCase() === name,
	);
	const byAccount = profiles.find(
		(profile) => profile.accountName.trim().toLowerCase() === name,
	);
	return (byProfile ?? byAccount)?.id ?? SKIP_USER;
}

// Reads "TMDB id 3, file path 1" from the match counts per method.
export function methodSummary(methods: Record<string, number>): string {
	return Object.entries(methods)
		.sort((first, second) => second[1] - first[1])
		.map(([method, count]) => `${METHOD_LABELS[method] ?? method} ${count}`)
		.join(", ");
}

function SampleList({
	title,
	samples,
	total,
}: {
	title: string;
	samples: PreviewSample[];
	total: number;
}) {
	const [open, setOpen] = useState(false);
	if (total === 0) return null;
	return (
		<div>
			<button
				type="button"
				onClick={() => setOpen(!open)}
				className="flex items-center gap-1 text-sm font-medium cursor-pointer"
			>
				{open ? (
					<ChevronDown className="w-4 h-4" />
				) : (
					<ChevronRight className="w-4 h-4" />
				)}
				{title} ({total})
			</button>
			{open && (
				<ul className="mt-2 space-y-1">
					{samples.map((sample, index) => (
						<li
							key={`${sample.name}-${index}`}
							className="text-sm p-2 bg-muted/50 rounded-lg"
						>
							<div className="flex flex-wrap items-center justify-between gap-2">
								<span className="font-medium">
									{sample.name}
								</span>
								<span className="text-xs text-muted-foreground">
									{sample.progress}
								</span>
							</div>
							{sample.match && (
								<div className="text-xs text-muted-foreground">
									{sample.match}, by{" "}
									{METHOD_LABELS[sample.method ?? ""] ??
										sample.method}
								</div>
							)}
							{sample.candidates.length > 0 && (
								<div className="text-xs text-muted-foreground">
									Could be {sample.candidates.join(" or ")}
								</div>
							)}
						</li>
					))}
					{total > samples.length && (
						<li className="text-xs text-muted-foreground">
							{countLabel(total - samples.length, "more item")}{" "}
							not listed
						</li>
					)}
				</ul>
			)}
		</div>
	);
}

function MappingHeading({ user }: { user: UserMappingInfo }) {
	return (
		<div className="flex flex-wrap items-center gap-2 font-semibold">
			{user.jellyfinUserName}
			<ArrowRight className="w-4 h-4 text-muted-foreground" />
			{user.profileName}
			<span className="text-xs text-muted-foreground font-normal">
				{user.accountName}
			</span>
		</div>
	);
}

export function PreviewCard({ user }: { user: PreviewUser }) {
	return (
		<div className={cardClass}>
			<MappingHeading user={user} />
			<table className="w-full text-sm">
				<thead>
					<tr className="text-left text-muted-foreground">
						<th className="py-1 font-medium">Type</th>
						{(Object.keys(RESULT_LABELS) as MatchResult[]).map(
							(result) => (
								<th key={result} className="py-1 font-medium">
									{RESULT_LABELS[result]}
								</th>
							),
						)}
					</tr>
				</thead>
				<tbody>
					{(Object.keys(KIND_LABELS) as Kind[]).map((kind) => (
						<tr key={kind} className="border-t border-border">
							<td className="py-1">{KIND_LABELS[kind]}</td>
							<td className="py-1">
								{user.counts[kind].matched}
							</td>
							<td className="py-1">
								{user.counts[kind].ambiguous}
							</td>
							<td className="py-1">
								{user.counts[kind].unmatched}
							</td>
						</tr>
					))}
				</tbody>
			</table>
			{user.totals.matched > 0 && (
				<p className="text-xs text-muted-foreground">
					Matched by {methodSummary(user.methods)}
				</p>
			)}
			<div className="space-y-2">
				{(Object.keys(RESULT_LABELS) as MatchResult[]).map((result) => (
					<SampleList
						key={result}
						title={RESULT_LABELS[result]}
						samples={user.samples[result]}
						total={user.totals[result]}
					/>
				))}
			</div>
		</div>
	);
}

export function ReportCard({ user }: { user: ReportUser }) {
	const importedTotal = Object.values(user.imported).reduce(
		(sum, count) => sum + count,
		0,
	);
	const importedParts = Object.entries(user.imported)
		.filter(([, count]) => count > 0)
		.map(([kind, count]) =>
			countLabel(count, IMPORTED_LABELS[kind] ?? kind),
		);
	return (
		<div className={cardClass}>
			<MappingHeading user={user} />
			{user.profileMissing ? (
				<div className="flex items-start gap-2 p-3 rounded-lg border text-sm bg-destructive/10 border-destructive/50">
					<XCircle className="w-4 h-4 text-destructive" />
					The profile was deleted before the import, so nothing was
					written for this user.
				</div>
			) : (
				<ul className="text-sm space-y-1">
					<li className="flex items-center gap-2">
						<CheckCircle className="w-4 h-4 text-green-500" />
						{importedTotal === 0
							? "Nothing new to import"
							: `Imported ${importedParts.join(", ")}`}
					</li>
					{user.unchanged > 0 && (
						<li className="text-muted-foreground">
							{countLabel(user.unchanged, "item")} already had as
							much progress in Kinora and stayed as they were
						</li>
					)}
					{user.removed > 0 && (
						<li className="text-muted-foreground">
							{countLabel(user.removed, "item")} left the library
							after the preview
						</li>
					)}
				</ul>
			)}
			<div className="space-y-2">
				<SampleList
					title="Imported"
					samples={user.samples.imported.map((sample) => ({
						...sample,
						kind: "movie",
						method: null,
						match: null,
						candidates: [],
					}))}
					total={importedTotal}
				/>
				<SampleList
					title="Skipped as ambiguous"
					samples={user.skipped.ambiguous}
					total={user.skippedCounts.ambiguous}
				/>
				<SampleList
					title="Skipped as not found"
					samples={user.skipped.unmatched}
					total={user.skippedCounts.unmatched}
				/>
			</div>
		</div>
	);
}

function ProgressCard({ job }: { job: ImportJob }) {
	const percent =
		job.progress.total > 0
			? Math.round((job.progress.done / job.progress.total) * 100)
			: 0;
	return (
		<div className={cardClass}>
			<div className="flex items-center gap-2 font-semibold">
				<Loader2 className="w-4 h-4 animate-spin" />
				{job.status === "previewing"
					? "Preparing the preview"
					: "Importing watch history"}
			</div>
			<p className="text-sm text-muted-foreground">{job.stage}</p>
			<div className="flex items-center gap-3">
				<div className="flex-1 bg-secondary rounded-full h-2 overflow-hidden">
					<div
						className="h-2 rounded-full transition-all bg-primary"
						style={{ width: `${percent}%` }}
					/>
				</div>
				<span className="text-sm font-medium">{percent}%</span>
			</div>
		</div>
	);
}

// One-time import of watched status, play counts, last played dates and resume points from a
// Jellyfin server. The address and credentials stay in this page's memory and are sent only
// with the requests that read Jellyfin.
export function JellyfinImportSection() {
	const { hasPermission } = usePermissions();
	const isAdmin = hasPermission("system.admin");
	const queryClient = useQueryClient();
	const toast = useToast();

	const [url, setUrl] = useState<string | null>(null);
	const [usePassword, setUsePassword] = useState(false);
	const [apiKey, setApiKey] = useState("");
	const [username, setUsername] = useState("");
	const [password, setPassword] = useState("");
	const [jellyfinUsers, setJellyfinUsers] = useState<JellyfinUser[] | null>(
		null,
	);
	const [serverLabel, setServerLabel] = useState("");
	const [userProfiles, setUserProfiles] = useState<Record<string, number>>(
		{},
	);
	const [pathMappings, setPathMappings] = useState<PathMapping[] | null>(
		null,
	);
	const [confirmImport, setConfirmImport] = useState(false);

	const { data: settings } = useQuery({
		queryKey: ["jellyfin-config"],
		queryFn: async () =>
			(await api.get("/settings/jellyfin/config"))
				.data as JellyfinSettings,
		enabled: isAdmin,
	});

	const { data: profiles = [] } = useQuery({
		queryKey: ["jellyfin-import-profiles"],
		queryFn: async () =>
			(await api.get("/jellyfin-import/profiles"))
				.data as KinoraProfile[],
		enabled: isAdmin,
	});

	const { data: job, isLoading: jobLoading } = useQuery({
		queryKey: JOB_QUERY_KEY,
		queryFn: async () =>
			(await api.get("/jellyfin-import/jobs/latest"))
				.data as ImportJob | null,
		enabled: isAdmin,
		refetchInterval: (query) => {
			const current = query.state.data as ImportJob | null | undefined;
			return current && RUNNING.has(current.status) ? 1000 : false;
		},
	});

	const serverUrl = url ?? settings?.url ?? "";
	const mappings = pathMappings ?? settings?.path_mappings ?? [];

	const credentials = () =>
		usePassword
			? { url: serverUrl, username, password }
			: { url: serverUrl, apiKey };

	const connectMutation = useMutation({
		mutationFn: async () =>
			(await api.post("/jellyfin-import/users", credentials())).data as {
				serverName: string | null;
				version: string | null;
				users: JellyfinUser[];
			},
		onSuccess: (result) => {
			setJellyfinUsers(result.users);
			setServerLabel(
				[result.serverName, result.version && `v${result.version}`]
					.filter(Boolean)
					.join(" "),
			);
			setUserProfiles(
				Object.fromEntries(
					result.users.map((user) => [
						user.id,
						suggestProfile(user, profiles),
					]),
				),
			);
		},
		onError: (error) => {
			setJellyfinUsers(null);
			toast.error("Couldn't connect to Jellyfin", {
				description: apiErrorMessage(error, ""),
			});
		},
	});

	const previewMutation = useMutation({
		mutationFn: async () =>
			(
				await api.post("/jellyfin-import/preview", {
					...credentials(),
					mappings: (jellyfinUsers ?? [])
						.filter(
							(user) =>
								(userProfiles[user.id] ?? SKIP_USER) !==
								SKIP_USER,
						)
						.map((user) => ({
							jellyfinUserId: user.id,
							jellyfinUserName: user.name,
							profileId: userProfiles[user.id],
						})),
					pathMappings: mappings.filter(
						(mapping) =>
							mapping.kinora_path.trim() &&
							mapping.jellyfin_path.trim(),
					),
				})
			).data as ImportJob,
		onSuccess: (started) => {
			// The preview task holds the credentials from here on, so the page forgets them.
			setApiKey("");
			setPassword("");
			setJellyfinUsers(null);
			queryClient.setQueryData(JOB_QUERY_KEY, started);
		},
		onError: (error) =>
			toast.error("Couldn't start the preview", {
				description: apiErrorMessage(error, ""),
			}),
	});

	const importMutation = useMutation({
		mutationFn: async (jobId: string) =>
			(await api.post(`/jellyfin-import/jobs/${jobId}/import`))
				.data as ImportJob,
		onSuccess: (started) =>
			queryClient.setQueryData(JOB_QUERY_KEY, started),
		onError: (error) =>
			toast.error("Couldn't start the import", {
				description: apiErrorMessage(error, ""),
			}),
	});

	const discardMutation = useMutation({
		mutationFn: async (jobId: string) =>
			api.delete(`/jellyfin-import/jobs/${jobId}`),
		onSuccess: () => queryClient.setQueryData(JOB_QUERY_KEY, null),
		onError: (error) =>
			toast.error("Couldn't clear the import", {
				description: apiErrorMessage(error, ""),
			}),
	});

	if (!isAdmin) return null;

	const profileOptions: SelectOption<number>[] = [
		{ value: SKIP_USER, label: "Don't import" },
		...profiles.map((profile) => ({
			value: profile.id,
			label: `${profile.name} (${profile.accountName})`,
			description: profile.isKids ? "Kids profile" : undefined,
		})),
	];
	const mappedCount = Object.values(userProfiles).filter(
		(profileId) => profileId !== SKIP_USER,
	).length;
	const canConnect =
		!!serverUrl.trim() &&
		(usePassword ? !!username.trim() : !!apiKey.trim());
	const updateMapping = (index: number, changes: Partial<PathMapping>) =>
		setPathMappings(
			mappings.map((mapping, i) =>
				i === index ? { ...mapping, ...changes } : mapping,
			),
		);

	const startOver = job ? (
		<button
			type="button"
			onClick={() => discardMutation.mutate(job.id)}
			disabled={discardMutation.isPending}
			className={secondaryButtonClass}
		>
			<RotateCcw className="w-4 h-4" />
			{job.status === "done" ? "Start a new import" : "Start over"}
		</button>
	) : null;

	const renderJob = (current: ImportJob) => {
		if (RUNNING.has(current.status)) return <ProgressCard job={current} />;
		const matchedTotal =
			current.preview?.users.reduce(
				(sum, user) => sum + user.totals.matched,
				0,
			) ?? 0;
		return (
			<>
				{(current.status === "failed" ||
					current.status === "interrupted") && (
					<div className="flex items-start gap-2 p-3 rounded-lg border text-sm bg-destructive/10 border-destructive/50">
						<XCircle className="w-4 h-4 text-destructive" />
						<div>
							<div className="font-medium">{current.stage}</div>
							<div className="text-xs text-muted-foreground">
								{current.error}
							</div>
						</div>
					</div>
				)}
				{current.status === "ready" && (
					<div className="flex items-start gap-2 p-3 rounded-lg border text-sm bg-muted/50 border-border">
						<AlertTriangle className="w-4 h-4 text-yellow-500" />
						Nothing has been written yet. Check the matches below,
						then import. Ambiguous and not found items are skipped.
					</div>
				)}
				{current.status === "done" && (
					<div className="flex items-start gap-2 p-3 rounded-lg border text-sm bg-green-500/10 border-green-500/20">
						<CheckCircle className="w-4 h-4 text-green-500" />
						Import finished
						{current.serverName && ` from ${current.serverName}`}
					</div>
				)}
				{current.report
					? current.report.users.map((user) => (
							<ReportCard key={user.jellyfinUserId} user={user} />
						))
					: current.preview?.users.map((user) => (
							<PreviewCard
								key={user.jellyfinUserId}
								user={user}
							/>
						))}
				<div className="flex flex-wrap items-center gap-3">
					{current.status === "ready" && (
						<button
							type="button"
							onClick={() => setConfirmImport(true)}
							disabled={
								matchedTotal === 0 || importMutation.isPending
							}
							className={primaryButtonClass}
						>
							<Download className="w-4 h-4" />
							Import {countLabel(matchedTotal, "item")}
						</button>
					)}
					{startOver}
				</div>
				<ConfirmModal
					isOpen={confirmImport}
					title="Import watch history"
					message="Kinora writes the matched items into the chosen profiles. Progress already in Kinora is never lowered."
					confirmText="Import"
					variant="info"
					onConfirm={() => {
						setConfirmImport(false);
						importMutation.mutate(current.id);
					}}
					onCancel={() => setConfirmImport(false)}
				/>
			</>
		);
	};

	return (
		<div>
			<PageHeader
				width="wide"
				title="Import from Jellyfin"
				description="Brings watched status, play counts, last played dates and resume points for movies, episodes and music over from a Jellyfin server. The address and sign-in are used for this import only and are never saved."
				gradientFrom="purple-600/10"
				gradientVia="violet-600/10"
				gradientTo="blue-600/10"
			/>
			<div className="px-6 py-8">
				<div className="space-y-6">
					{jobLoading ? (
						<div className="text-center py-8 text-muted-foreground">
							Loading...
						</div>
					) : job ? (
						renderJob(job)
					) : (
						<>
							<div className={cardClass}>
								<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
									<div>
										<label
											htmlFor="jellyfin-import-url"
											className="block text-sm font-medium mb-1"
										>
											Server URL
										</label>
										<input
											id="jellyfin-import-url"
											type="url"
											value={serverUrl}
											onChange={(e) =>
												setUrl(e.target.value)
											}
											placeholder="http://jellyfin:8096"
											className={inputClass}
										/>
									</div>
									<div>
										<span className="block text-sm font-medium mb-1">
											Sign in with
										</span>
										<div className="flex gap-2">
											{[false, true].map((option) => (
												<button
													key={String(option)}
													type="button"
													onClick={() =>
														setUsePassword(option)
													}
													className={`px-3 py-2 text-sm rounded-lg transition cursor-pointer ${
														usePassword === option
															? "bg-primary text-primary-foreground"
															: "bg-muted hover:bg-muted/80"
													}`}
												>
													{option
														? "Username and password"
														: "API key"}
												</button>
											))}
										</div>
									</div>
								</div>
								{usePassword ? (
									<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
										<div>
											<label
												htmlFor="jellyfin-import-username"
												className="block text-sm font-medium mb-1"
											>
												Username
											</label>
											<input
												id="jellyfin-import-username"
												type="text"
												autoComplete="off"
												value={username}
												onChange={(e) =>
													setUsername(e.target.value)
												}
												className={inputClass}
											/>
										</div>
										<div>
											<label
												htmlFor="jellyfin-import-password"
												className="block text-sm font-medium mb-1"
											>
												Password
											</label>
											<input
												id="jellyfin-import-password"
												type="password"
												autoComplete="off"
												value={password}
												onChange={(e) =>
													setPassword(e.target.value)
												}
												className={inputClass}
											/>
										</div>
									</div>
								) : (
									<div>
										<label
											htmlFor="jellyfin-import-key"
											className="block text-sm font-medium mb-1"
										>
											API key
										</label>
										<input
											id="jellyfin-import-key"
											type="password"
											autoComplete="off"
											value={apiKey}
											onChange={(e) =>
												setApiKey(e.target.value)
											}
											placeholder="Created in Jellyfin under Dashboard, API Keys"
											className={inputClass}
										/>
									</div>
								)}
								<p className="text-xs text-muted-foreground">
									An API key or an administrator sign-in reads
									every Jellyfin user. Any other sign-in reads
									only its own history.
								</p>
								<div className="flex flex-wrap items-center gap-3">
									<button
										type="button"
										onClick={() => connectMutation.mutate()}
										disabled={
											!canConnect ||
											connectMutation.isPending
										}
										className={secondaryButtonClass}
									>
										{connectMutation.isPending ? (
											<Loader2 className="w-4 h-4 animate-spin" />
										) : (
											<Plug className="w-4 h-4" />
										)}
										Connect
									</button>
									{jellyfinUsers && (
										<span className="flex items-center gap-1 text-sm text-green-500">
											<CheckCircle className="w-4 h-4" />
											Connected
											{serverLabel &&
												` to ${serverLabel}`}
										</span>
									)}
								</div>
							</div>

							{jellyfinUsers && (
								<div className={cardClass}>
									<div>
										<h3 className="font-semibold">
											Profiles
										</h3>
										<p className="text-xs text-muted-foreground mt-1">
											Pick the Kinora profile that
											receives each Jellyfin user&apos;s
											history.
										</p>
									</div>
									{jellyfinUsers.length === 0 && (
										<p className="text-sm text-muted-foreground">
											This sign-in can read no Jellyfin
											users.
										</p>
									)}
									{jellyfinUsers.map((user) => (
										<div
											key={user.id}
											className="grid grid-cols-1 md:grid-cols-2 gap-4"
										>
											<div className="flex items-center gap-2 text-sm font-medium">
												{user.name}
												{user.isAdmin && (
													<span className="text-xs text-muted-foreground font-normal">
														Administrator
													</span>
												)}
											</div>
											<SelectDropdown
												value={
													userProfiles[user.id] ??
													SKIP_USER
												}
												options={profileOptions}
												onChange={(profileId) =>
													setUserProfiles({
														...userProfiles,
														[user.id]: profileId,
													})
												}
												ariaLabel={`Profile for ${user.name}`}
											/>
										</div>
									))}
								</div>
							)}

							{jellyfinUsers && (
								<div className={cardClass}>
									<div>
										<h3 className="font-semibold">
											Path mappings
										</h3>
										<p className="text-xs text-muted-foreground mt-1">
											Used to match items by file path
											when Jellyfin sees the library at a
											different path than Kinora. Filled
											in from the Jellyfin settings and
											used for this import only.
										</p>
									</div>
									{mappings.map((mapping, index) => (
										<div
											key={index}
											className="flex items-center gap-2"
										>
											<input
												type="text"
												value={mapping.jellyfin_path}
												onChange={(e) =>
													updateMapping(index, {
														jellyfin_path:
															e.target.value,
													})
												}
												placeholder="Jellyfin path, e.g. /data/movies"
												className={`flex-1 font-mono ${inputClass}`}
											/>
											<ArrowRight className="w-4 h-4 text-muted-foreground" />
											<input
												type="text"
												value={mapping.kinora_path}
												onChange={(e) =>
													updateMapping(index, {
														kinora_path:
															e.target.value,
													})
												}
												placeholder="Kinora path, e.g. /media/movies"
												className={`flex-1 font-mono ${inputClass}`}
											/>
											<button
												type="button"
												onClick={() =>
													setPathMappings(
														mappings.filter(
															(_, i) =>
																i !== index,
														),
													)
												}
												className="p-1.5 bg-muted rounded hover:bg-muted/80 transition cursor-pointer"
												title="Remove mapping"
											>
												<Trash2 className="w-3.5 h-3.5" />
											</button>
										</div>
									))}
									<button
										type="button"
										onClick={() =>
											setPathMappings([
												...mappings,
												{
													kinora_path: "",
													jellyfin_path: "",
												},
											])
										}
										className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-muted hover:bg-muted/80 transition cursor-pointer"
									>
										<Plus className="w-3.5 h-3.5" />
										Add mapping
									</button>
								</div>
							)}

							{jellyfinUsers && (
								<div className="flex flex-wrap items-center gap-3">
									<button
										type="button"
										onClick={() => previewMutation.mutate()}
										disabled={
											mappedCount === 0 ||
											!canConnect ||
											previewMutation.isPending
										}
										className={primaryButtonClass}
									>
										{previewMutation.isPending ? (
											<Loader2 className="w-4 h-4 animate-spin" />
										) : (
											<Search className="w-4 h-4" />
										)}
										Preview
									</button>
									<span className="text-xs text-muted-foreground">
										{countLabel(mappedCount, "user")} to
										import. Nothing is written until the
										preview is checked.
									</span>
								</div>
							)}
						</>
					)}
				</div>
			</div>
		</div>
	);
}

export default JellyfinImportSection;
