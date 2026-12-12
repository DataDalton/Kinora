"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Download,
	ExternalLink,
	GitBranch,
	Loader2,
	Package,
	RefreshCw,
	Store,
	Tv,
} from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { formatBytes } from "@/lib/format";
import { useIsHydrated } from "@/lib/useIsHydrated";
import { usePermissions } from "@/contexts/PermissionContext";
import {
	shortDownloadLink,
	TV_APP_QUERY_KEY,
	TV_APP_REPOSITORY_SETTING,
	useAndroidRelease,
	type AndroidRelease,
} from "@/lib/api/tvApp";

const cardClass = "bg-card rounded-lg border border-border p-6";
// Cards in Watch mode use the rounder corners of the other Watch pages.
const watchCardClass = "bg-card rounded-2xl border border-border p-6";

// stacked is the column of the manage page. watch spreads the page over the full width.
export type TvAppLayout = "stacked" | "watch";
const linkButtonClass =
	"inline-flex items-center gap-2 px-4 py-2 rounded-lg border border-border hover:bg-accent transition text-sm cursor-pointer";

function formatReleaseDate(value: string | null): string | null {
	if (!value) return null;
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return date.toLocaleDateString(undefined, {
		year: "numeric",
		month: "long",
		day: "numeric",
	});
}

// The install steps as a title and the text after it, shared by both layouts.
function installSteps(shortLink: string): { title: string; body: ReactNode }[] {
	return [
		{
			title: "Install Downloader.",
			body: (
				<>
					On the TV, open Google Play on Android TV and Google TV, or
					the Amazon Appstore on Fire TV. Search for Downloader by
					AFTVnews and install it.
				</>
			),
		},
		{
			title: "Let Downloader install apps.",
			body: (
				<ul className="list-disc pl-5 mt-2 space-y-2">
					<li>
						Android TV and Google TV. Open Settings, then Apps, then
						Security and restrictions, then Unknown sources, and
						turn on Downloader. If that menu is missing, open
						Settings, then System, then About, and press select on
						Android TV OS build seven times to show the developer
						options first.
					</li>
					<li>
						Fire TV. Open Settings, then My Fire TV, then Developer
						options, then Install unknown apps, and turn on
						Downloader. If Developer options is missing, open
						Settings, then My Fire TV, then About, and press select
						on the device name seven times.
					</li>
				</ul>
			),
		},
		{
			title: "Type the address.",
			body: (
				<>
					Open Downloader, select the address field and type{" "}
					<span className="font-mono font-semibold text-foreground break-all">
						{shortLink}
					</span>
					, then select Go. The TV has to reach this server at that
					address.
				</>
			),
		},
		{
			title: "Install the app.",
			body: (
				<>
					When the download finishes, select Install, then Open.
					Downloader then offers to delete the APK file, which is no
					longer needed.
				</>
			),
		},
		{
			title: "Sign in.",
			body: (
				<>
					Enter this server&apos;s address in Kinora on the TV, then
					scan the QR code it shows with a signed-in phone.
				</>
			),
		},
	];
}

function InstallSteps({
	shortLink,
	layout,
}: {
	shortLink: string;
	layout: TvAppLayout;
}) {
	const steps = installSteps(shortLink);
	if (layout === "watch")
		return (
			<section aria-label="Install with Downloader">
				<h2
					className="font-semibold inline-flex items-center gap-3 mb-5"
					style={{ fontSize: "clamp(1.25rem, 1.8vw, 1.75rem)" }}
				>
					<Tv className="w-6 h-6 text-primary" />
					Install with Downloader
				</h2>
				<ol
					className="grid gap-4"
					style={{
						gridTemplateColumns:
							"repeat(auto-fit, minmax(min(100%, 260px), 1fr))",
					}}
				>
					{steps.map((step, index) => (
						<li
							key={step.title}
							className="rounded-2xl border border-border bg-card p-5 flex flex-col gap-3"
						>
							<span
								className="inline-flex items-center justify-center rounded-full bg-primary/10 text-primary font-bold tabular-nums"
								style={{ width: 40, height: 40 }}
								aria-hidden
							>
								{index + 1}
							</span>
							<p className="font-semibold text-lg">
								{step.title}
							</p>
							<div className="text-muted-foreground">
								{step.body}
							</div>
						</li>
					))}
				</ol>
			</section>
		);
	return (
		<section className={cardClass}>
			<h2 className="text-xl font-semibold mb-4 flex items-center gap-2">
				<Tv className="w-5 h-5" />
				Install with Downloader
			</h2>
			<ol
				className="pl-5 space-y-4 text-muted-foreground"
				style={{ listStyleType: "decimal" }}
			>
				{steps.map((step) => (
					<li key={step.title}>
						<span className="text-foreground font-medium">
							{step.title}
						</span>{" "}
						{step.body}
					</li>
				))}
			</ol>
		</section>
	);
}

function StoreNotes({ layout }: { layout: TvAppLayout }) {
	return (
		<section
			className={
				layout === "watch" ? `${watchCardClass} h-full` : cardClass
			}
		>
			<h2 className="text-xl font-semibold mb-2 flex items-center gap-2">
				<Store className="w-5 h-5" />
				Google Play and Amazon Appstore
			</h2>
			<p className="text-muted-foreground">
				Listings in Google Play and the Amazon Appstore come later.
				Until then, install the APK with Downloader. The app looks for
				newer releases on GitHub and offers to update itself.
			</p>
		</section>
	);
}

function ReleaseCard({
	release,
	shortLink,
	layout,
}: {
	release: AndroidRelease;
	shortLink: string;
	layout: TvAppLayout;
}) {
	const released = formatReleaseDate(release.publishedAt);
	const watch = layout === "watch";
	return (
		<section
			className={watch ? watchCardClass : cardClass}
			style={
				watch
					? {
							background:
								"radial-gradient(ellipse at top left, rgba(59, 130, 246, 0.22), transparent 60%), var(--card)",
							padding: "clamp(20px, 2.5vw, 40px)",
						}
					: undefined
			}
		>
			<div
				className={
					watch
						? "flex flex-wrap gap-8 items-center"
						: "flex flex-wrap gap-6 items-center justify-center"
				}
			>
				{release.qrCode && (
					<div className="flex flex-col items-center gap-2 flex-shrink-0">
						{/* eslint-disable-next-line @next/next/no-img-element --
						     The API returns this as a data URI, which next/image cannot optimize. */}
						<img
							src={release.qrCode}
							alt="QR code that downloads the TV app APK"
							className="rounded-2xl"
							style={{
								width: "min(320px, 70vw)",
								maxWidth: "100%",
								height: "auto",
								aspectRatio: "1 / 1",
								imageRendering: "pixelated",
								background: "#ffffff",
							}}
						/>
						<p className="text-sm text-muted-foreground">
							Scan to download the APK
						</p>
					</div>
				)}
				<div
					className="flex-1 min-w-0 space-y-4 w-full"
					style={{ flex: watch ? "1 1 360px" : "1 1 280px" }}
				>
					<div>
						<p className="text-sm text-muted-foreground">
							Newest version
						</p>
						<p
							className="text-3xl font-bold"
							style={
								watch
									? {
											fontSize:
												"clamp(2rem, 3.5vw, 3.5rem)",
											lineHeight: 1.1,
										}
									: undefined
							}
						>
							{release.version}
						</p>
						<p className="text-sm text-muted-foreground">
							{[
								released && `Released ${released}`,
								release.size !== null &&
									formatBytes(release.size),
							]
								.filter(Boolean)
								.join(" · ")}
						</p>
					</div>
					<div>
						<p className="text-sm text-muted-foreground">
							Short link for Downloader
						</p>
						<p
							className="font-mono font-bold break-all"
							style={{ fontSize: "clamp(1.25rem, 3vw, 2rem)" }}
						>
							{shortLink}
						</p>
					</div>
					{release.sha256 && (
						<div>
							<p className="text-sm text-muted-foreground">
								SHA-256
							</p>
							<p className="font-mono text-xs break-all">
								{release.sha256}
							</p>
						</div>
					)}
					<div className="flex flex-wrap gap-2">
						{release.downloadUrl && (
							<a
								href={release.downloadUrl}
								className="inline-flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition text-sm cursor-pointer max-w-full break-all"
							>
								<Download className="w-4 h-4 shrink-0" />
								Download {release.fileName}
							</a>
						)}
						{release.releaseUrl && (
							<a
								href={release.releaseUrl}
								target="_blank"
								rel="noopener noreferrer"
								className={linkButtonClass}
							>
								<ExternalLink className="w-4 h-4" />
								Release on GitHub
							</a>
						)}
					</div>
				</div>
				{watch && release.notes && (
					<div
						className="min-w-0 rounded-xl border border-border p-5"
						style={{
							flex: "1 1 300px",
							background: "rgba(10, 10, 10, 0.35)",
						}}
					>
						<h3 className="font-semibold mb-2">What&apos;s new</h3>
						<p
							className="text-sm text-muted-foreground"
							style={{ whiteSpace: "pre-wrap" }}
						>
							{release.notes}
						</p>
					</div>
				)}
			</div>
			{!watch && release.notes && (
				<div className="mt-6 pt-6 border-t border-border">
					<h3 className="font-semibold mb-2">What&apos;s new</h3>
					<p
						className="text-sm text-muted-foreground"
						style={{ whiteSpace: "pre-wrap" }}
					>
						{release.notes}
					</p>
				</div>
			)}
		</section>
	);
}

function EmptyRelease({
	release,
	layout,
}: {
	release: AndroidRelease;
	layout: TvAppLayout;
}) {
	const watch = layout === "watch";
	return (
		<section
			className={`${watch ? watchCardClass : cardClass} text-center`}
			style={
				watch ? { padding: "clamp(32px, 5vw, 72px) 24px" } : undefined
			}
		>
			<Package className="w-10 h-10 mx-auto mb-3 text-muted-foreground" />
			<h2 className="text-xl font-bold mb-2">No TV app release yet</h2>
			<p className="text-muted-foreground mb-4">
				{release.version
					? `Release ${release.version} on GitHub has no APK. The download appears here once a release carries one.`
					: "The download appears here once the first release is published on GitHub."}
			</p>
			<a
				href={release.releasesUrl}
				target="_blank"
				rel="noopener noreferrer"
				className={linkButtonClass}
			>
				<ExternalLink className="w-4 h-4" />
				{release.repository} releases
			</a>
		</section>
	);
}

// The GitHub repository the releases come from. Only administrators can read or change it.
function ReleaseSource({ layout }: { layout: TvAppLayout }) {
	const queryClient = useQueryClient();
	const settingQueryKey = ["settings", TV_APP_REPOSITORY_SETTING];
	const [draft, setDraft] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState(false);

	const { data: stored, isError } = useQuery<string>({
		queryKey: settingQueryKey,
		queryFn: async () => {
			const response = await api.get(
				`/settings/${TV_APP_REPOSITORY_SETTING}`,
			);
			return String(response.data.value ?? "");
		},
		retry: false,
	});

	const save = useMutation({
		mutationFn: async (value: string) => {
			await api.put(`/settings/${TV_APP_REPOSITORY_SETTING}`, { value });
		},
		onSuccess: () => {
			setError(null);
			setDraft(null);
			setSaved(true);
			setTimeout(() => setSaved(false), 3000);
			queryClient.invalidateQueries({ queryKey: settingQueryKey });
			queryClient.invalidateQueries({ queryKey: TV_APP_QUERY_KEY });
		},
		onError: (failure: unknown) => {
			setSaved(false);
			setError(apiErrorMessage(failure, "Failed to save the repository"));
		},
	});

	if (isError || stored === undefined) return null;
	const value = draft ?? stored;
	const changed = value.trim() !== "" && value.trim() !== stored;

	return (
		<section
			className={
				layout === "watch" ? `${watchCardClass} h-full` : cardClass
			}
		>
			<h2 className="text-xl font-semibold mb-1 flex items-center gap-2">
				<GitBranch className="w-5 h-5" />
				Release source
			</h2>
			<p className="text-sm text-muted-foreground mb-3">
				The GitHub repository whose newest release this page offers,
				written as owner/name.
			</p>
			<form
				className="flex flex-wrap items-center gap-2"
				onSubmit={(event) => {
					event.preventDefault();
					if (changed) save.mutate(value.trim());
				}}
			>
				<input
					type="text"
					value={value}
					onChange={(event) => setDraft(event.target.value)}
					aria-label="GitHub repository"
					spellCheck={false}
					className="w-64 max-w-full px-3 py-2 rounded-lg bg-background border border-border text-sm focus:outline-none"
				/>
				<button
					type="submit"
					disabled={!changed || save.isPending}
					className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed"
				>
					{save.isPending && (
						<Loader2 className="w-4 h-4 animate-spin" />
					)}
					Save
				</button>
				{saved && (
					<span className="text-sm text-green-800 dark:text-green-200">
						Saved
					</span>
				)}
			</form>
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
		</section>
	);
}

// Everything the TV app page shows. The manage page and the Watch mode page both render it.
export default function TvAppDetails({
	layout = "stacked",
}: {
	layout?: TvAppLayout;
}) {
	const hydrated = useIsHydrated();
	const { hasPermission } = usePermissions();
	const release = useAndroidRelease();
	const origin = hydrated ? window.location.origin : "";
	const shortLink = release.data
		? shortDownloadLink(origin, release.data.shortPath)
		: "";

	return (
		<div className={layout === "watch" ? "space-y-8" : "space-y-6"}>
			{release.isPending ? (
				<div className="flex justify-center py-12">
					<Loader2 className="w-8 h-8 animate-spin text-primary" />
				</div>
			) : release.isError ? (
				<section className={`${cardClass} text-center`}>
					<p className="text-destructive mb-4" role="alert">
						{apiErrorMessage(
							release.error,
							"The TV app release could not be loaded.",
						)}
					</p>
					<button
						type="button"
						onClick={() => release.refetch()}
						className={linkButtonClass}
					>
						<RefreshCw className="w-4 h-4" />
						Try again
					</button>
				</section>
			) : release.data.available ? (
				<>
					<ReleaseCard
						release={release.data}
						shortLink={shortLink}
						layout={layout}
					/>
					<InstallSteps shortLink={shortLink} layout={layout} />
				</>
			) : (
				<EmptyRelease release={release.data} layout={layout} />
			)}
			<div
				className={layout === "watch" ? "grid gap-6" : "space-y-6"}
				style={
					layout === "watch"
						? {
								gridTemplateColumns:
									"repeat(auto-fit, minmax(min(100%, 420px), 1fr))",
							}
						: undefined
				}
			>
				<StoreNotes layout={layout} />
				{hasPermission("system.admin") && (
					<ReleaseSource layout={layout} />
				)}
			</div>
		</div>
	);
}
