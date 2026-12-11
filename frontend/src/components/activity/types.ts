// A download history row from GET /history/.
export interface DownloadRow {
	id: number;
	media_id: number;
	media_type: string;
	// The item's detail page, from the backend.
	item_url: string | null;
	torrent_hash: string;
	torrent_title: string;
	indexer: string;
	quality: string;
	size: number;
	status: string;
	// Fraction from 0 to 1, as reported by the download client.
	progress: number;
	download_client: string;
	download_mode?: string;
	started_at: string;
	completed_at: string | null;
	error_message: string | null;
	trust_category?: string | null;
	safety_template?: string | null;
}

// An automatic download held while Kinora checks a fresh malware report on it, see mesh holds.
export interface HeldDownload {
	id: number;
	info_hash: string;
	media_type: string;
	media_id: number;
	title: string | null;
	reason: string;
	state: "held" | "released" | "blocked" | "expired";
	held_at: string;
	hold_until: string;
	resolved_at: string | null;
}

export const formatDate = (dateString: string) => {
	if (!dateString) return "N/A";
	return new Date(dateString).toLocaleString();
};
