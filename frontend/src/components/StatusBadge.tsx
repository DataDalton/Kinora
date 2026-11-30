// Badges for download history and library item statuses, so every page names a status the same way.

export type BadgeTone = "green" | "blue" | "yellow" | "red" | "gray";

const TONE_CLASSES: Record<BadgeTone, string> = {
	green: "bg-green-500/20 text-green-400 border-green-500/50",
	blue: "bg-blue-500/20 text-blue-400 border-blue-500/50",
	yellow: "bg-yellow-500/20 text-yellow-400 border-yellow-500/50",
	red: "bg-red-500/20 text-red-400 border-red-500/50",
	gray: "bg-gray-500/20 text-gray-400 border-gray-500/50",
};

const SIZE_CLASSES = {
	small: "px-2 py-1 text-xs",
	large: "px-3 py-1 text-sm",
};

export type BadgeSize = keyof typeof SIZE_CLASSES;

interface StatusInfo {
	label: string;
	tone: BadgeTone;
}

// Download history statuses, from the download_history table.
const DOWNLOAD_STATUSES: Record<string, StatusInfo> = {
	pending: { label: "Pending", tone: "yellow" },
	downloading: { label: "Downloading", tone: "blue" },
	processing: { label: "Importing", tone: "blue" },
	completed: { label: "Completed", tone: "green" },
	failed: { label: "Failed", tone: "red" },
	import_failed: { label: "Import failed", tone: "red" },
};

// Library item statuses for movies, shows, anime, albums and tracks.
const MEDIA_STATUSES: Record<string, StatusInfo> = {
	wanted: { label: "Wanted", tone: "yellow" },
	downloading: { label: "Downloading", tone: "blue" },
	downloaded: { label: "Downloaded", tone: "green" },
};

// A status the maps above do not list, as words with a leading capital.
function fallbackLabel(status: string): string {
	const words = status.replace(/_/g, " ").trim();
	if (!words) return "Unknown";
	return words.charAt(0).toUpperCase() + words.slice(1);
}

export function downloadStatusInfo(status: string): StatusInfo {
	return (
		DOWNLOAD_STATUSES[status] ?? {
			label: fallbackLabel(status),
			tone: "gray",
		}
	);
}

export function downloadStatusLabel(status: string): string {
	return downloadStatusInfo(status).label;
}

// A library item's status. An item with a file counts as downloaded whatever its status says.
export function mediaStatusInfo(status: string, hasFile = false): StatusInfo {
	if (hasFile) return MEDIA_STATUSES.downloaded;
	return (
		MEDIA_STATUSES[status] ?? { label: fallbackLabel(status), tone: "gray" }
	);
}

export function StatusBadge({
	label,
	tone,
	size = "small",
}: {
	label: string;
	tone: BadgeTone;
	size?: BadgeSize;
}) {
	return (
		<span
			className={`${SIZE_CLASSES[size]} rounded border font-medium ${TONE_CLASSES[tone]}`}
		>
			{label}
		</span>
	);
}

export function DownloadStatusBadge({
	status,
	size,
}: {
	status: string;
	size?: BadgeSize;
}) {
	const info = downloadStatusInfo(status);
	return <StatusBadge label={info.label} tone={info.tone} size={size} />;
}

export function MediaStatusBadge({
	status,
	hasFile = false,
	size,
}: {
	status: string;
	hasFile?: boolean;
	size?: BadgeSize;
}) {
	const info = mediaStatusInfo(status, hasFile);
	return <StatusBadge label={info.label} tone={info.tone} size={size} />;
}
